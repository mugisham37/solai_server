"""Generation orchestration — five fixed stages, four-outcome result model."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.registry import AIProviders
from app.core.errors import NotFoundError, ValidationAppError
from app.core.security import hash_token, new_id
from app.core.settings import Settings
from app.models.draft import DraftRow
from app.models.generation import CategoryPriceBaselineRow, GenerationJobRow
from app.schemas.draft import (
    Draft,
    DraftGeneratedImage,
    DraftImageCollection,
    PriceSuggestion,
    ProvenanceMetadata,
)
from app.schemas.generation import (
    GENERATION_STAGES,
    AnalyseAndBuildInput,
    AnalyseAndBuildResult,
    GenerationAllowanceEvent,
    GenerationProgressEvent,
    GenerationStageEvent,
    GenerationStreamEvent,
    OutcomeBlocked,
    OutcomeDraft,
    OutcomeError,
    OutcomeUnclear,
    RegenerateScenesInput,
    RewriteDescriptionInput,
    RewriteDescriptionResult,
)
from app.services.allowance import AllowanceService

EventSink = Callable[[GenerationStreamEvent], Awaitable[None]]

FEE_RATE_FREE = 0.03


class GenerationOrchestrator:
    def __init__(
        self,
        session: AsyncSession,
        providers: AIProviders,
        settings: Settings,
        *,
        publish: EventSink | None = None,
    ) -> None:
        self._session = session
        self._providers = providers
        self._settings = settings
        self._publish = publish
        self._allowance = AllowanceService(session, settings)

    async def analyse_and_build(
        self,
        *,
        job: GenerationJobRow,
        input_data: AnalyseAndBuildInput,
        subject_key: str,
    ) -> AnalyseAndBuildResult:
        charged = False
        try:
            remaining = await self._allowance.remaining(subject_key)
            await self._emit(GenerationAllowanceEvent(remaining=remaining))

            # --- moderation before any paid call ---
            blocked = await self._providers.moderation.moderate_images(
                image_urls=list(input_data.imageUrls),
                hint=input_data.hint,
            )
            if blocked and blocked.policy_blocked:
                result: AnalyseAndBuildResult = OutcomeBlocked(
                    reason=blocked.policy_reason or "Blocked by policy",
                    rule=blocked.policy_rule or "policy",
                )
                await self._persist_result(job, result, charged=False)
                return result

            await self._emit_stage(0)
            # Charge only when a real provider call is about to run.
            remaining = await self._allowance.charge(
                subject_key,
                job_id=job.id,
                idempotency_key=f"charge:{job.id}",
            )
            charged = True
            job.charged_allowance = True
            await self._emit(GenerationAllowanceEvent(remaining=remaining))

            extraction = await self._providers.vision.analyse(
                image_urls=list(input_data.imageUrls),
                hint=input_data.hint,
            )
            if extraction.unclear or extraction.confidence < 0.45:
                primary = input_data.imageUrls[0] if input_data.imageUrls else ""
                result = OutcomeUnclear(
                    imageUrl=primary,
                    issues=extraction.issues or ["Could not identify the item clearly"],
                )
                await self._persist_result(job, result, charged=True)
                return result

            await self._emit_progress(20)
            await self._emit_stage(1)
            copy = await self._providers.copywriter.write_listing(
                extraction=extraction,
                hint=input_data.hint,
            )
            await self._emit_progress(40)

            scene_styles = input_data.sceneStyles or [
                "clean-white",
                "market-stall",
                "on-the-wrist",
                "flat-lay",
                "outdoors-kigali",
            ]
            aspect = input_data.aspectRatio or "1:1"
            source = input_data.imageUrls[0] if input_data.imageUrls else ""

            await self._emit_stage(2)
            scenes = await self._providers.scenes.generate_scenes(
                source_image_url=source,
                scene_styles=list(scene_styles)[:5],
                aspect_ratio=aspect,
                item_hint=extraction.item,
            )
            await self._emit_progress(65)

            await self._emit_stage(3)
            price = await self._suggest_price(extraction.category)
            from app.ai.interfaces import PriceNumbers

            price_numbers = PriceNumbers(
                amount_minor=price.amountMinor,
                currency=price.currency,
                confidence=price.confidence,
                comparison_count=price.comparisonCount,
                sold_count=price.soldCount,
                median_minor=price.medianMinor,
                closest_match_minor=price.closestMatchMinor,
                range_low_minor=price.rangeLowMinor,
                range_high_minor=price.rangeHighMinor,
                fee_minor=price.feeMinor,
                payout_minor=price.payoutMinor,
                explanation=price.explanation,
            )
            explained = await self._providers.price_explainer.explain(
                numbers=price_numbers,
                category=extraction.category,
            )
            price = price.model_copy(update={"explanation": explained})
            await self._emit_progress(85)

            await self._emit_stage(4)
            draft = await self._assemble_draft(
                draft_id=input_data.draftId or job.draft_id,
                source_url=source,
                extraction=extraction,
                copy=copy,
                scenes=scenes,
                price=price,
                scene_styles=list(scene_styles),
                aspect_ratio=aspect,
            )
            await self._emit_progress(100)
            remaining = await self._allowance.remaining(subject_key)
            await self._emit(GenerationAllowanceEvent(remaining=remaining))

            # Persist captions cache onto draft payload under a side key in job result.
            result = OutcomeDraft(draft=draft, allowanceRemaining=remaining)
            await self._persist_result(
                job,
                result,
                charged=True,
                extras={"captions": copy.captions, "tone_variants_en": copy.tone_variants_en},
            )
            await self._write_draft_payload(draft, captions=copy.captions)
            return result
        except ValidationAppError as exc:
            result = OutcomeError(message=exc.message, chargedAllowance=charged)
            await self._persist_result(job, result, charged=charged)
            return result
        except Exception as exc:  # noqa: BLE001
            result = OutcomeError(message=str(exc), chargedAllowance=charged)
            await self._persist_result(job, result, charged=charged)
            return result

    async def rewrite_description(
        self,
        *,
        input_data: RewriteDescriptionInput,
        subject_key: str,
        job_id: str,
    ) -> RewriteDescriptionResult:
        remaining = await self._allowance.charge(
            subject_key,
            job_id=job_id,
            idempotency_key=f"rewrite:{job_id}",
        )
        extraction_stub = await self._providers.vision.analyse(
            image_urls=[input_data.draft.images.original.url],
            hint=input_data.draft.title.get("en"),
        )
        copy = await self._providers.copywriter.write_listing(
            extraction=extraction_stub,
            hint=None,
            tone=input_data.tone,
        )
        description = dict(input_data.draft.description)
        if input_data.locale.startswith("rw"):
            description["rw"] = copy.description_rw
        else:
            description["en"] = copy.tone_variants_en.get(input_data.tone, copy.description_en)
        return RewriteDescriptionResult(description=description, allowanceRemaining=remaining)

    async def regenerate_scenes(
        self,
        *,
        input_data: RegenerateScenesInput,
        subject_key: str,
        job_id: str,
        publish: EventSink | None = None,
    ) -> dict[str, Any]:
        if publish:
            self._publish = publish
        for i, stage in enumerate(GENERATION_STAGES):
            if stage["id"] == "scenes":
                await self._emit_stage(i)
                break
        remaining = await self._allowance.charge(
            subject_key,
            job_id=job_id,
            idempotency_key=f"scenes:{job_id}",
        )
        scenes = await self._providers.scenes.generate_scenes(
            source_image_url=input_data.draft.images.original.url,
            scene_styles=list(input_data.sceneStyles),
            aspect_ratio=input_data.aspectRatio,
            item_hint=input_data.draft.title.get("en", ""),
        )
        images = [
            DraftGeneratedImage(
                id=new_id(),
                locked=False,
                url=s.url,
                thumbnailUrl=s.thumbnail_url,
                sceneLabel=s.scene_label,
                provenanceMetadata=ProvenanceMetadata.model_validate(s.provenance),
                galleryOrder=10 + i,
            ).model_dump(mode="json")
            for i, s in enumerate(scenes)
        ]
        await self._emit_progress(100)
        return {"images": images, "allowanceRemaining": remaining}

    async def _suggest_price(self, category: str) -> PriceSuggestion:
        stmt = select(CategoryPriceBaselineRow).where(
            CategoryPriceBaselineRow.category == category,
            CategoryPriceBaselineRow.condition == "new",
            CategoryPriceBaselineRow.currency == "RWF",
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        if row is None:
            stmt = select(CategoryPriceBaselineRow).where(
                CategoryPriceBaselineRow.category == "General goods",
                CategoryPriceBaselineRow.condition == "new",
            )
            row = (await self._session.execute(stmt)).scalar_one_or_none()

        if row is None:
            median = 8000
            low, high = 4000, 14000
            explanation = "Baseline estimate — category table not seeded."
        else:
            median = row.median_minor
            low, high = row.range_low_minor, row.range_high_minor
            explanation = row.explanation_template

        fee = int(round(median * FEE_RATE_FREE))
        return PriceSuggestion(
            amountMinor=median,
            currency="RWF",
            confidence="low",
            comparisonCount=0,
            soldCount=0,
            medianMinor=median,
            closestMatchMinor=median,
            rangeLowMinor=low,
            rangeHighMinor=high,
            explanation=explanation,
            feeMinor=fee,
            payoutMinor=median - fee,
        )

    async def _assemble_draft(
        self,
        *,
        draft_id: str,
        source_url: str,
        extraction: Any,
        copy: Any,
        scenes: list[Any],
        price: PriceSuggestion,
        scene_styles: list[str],
        aspect_ratio: str,
    ) -> Draft:
        existing = await self._session.get(DraftRow, draft_id)
        if existing is None:
            raise NotFoundError("Draft not found")
        current = Draft.model_validate(existing.payload)
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        # Keep locked original; refresh URL if client uploaded a real photo.
        original = current.images.original
        if source_url and source_url != original.url and not source_url.startswith("data:image/svg"):
            original = original.model_copy(update={"url": source_url, "thumbnailUrl": source_url})

        generated = [
            DraftGeneratedImage(
                id=new_id(),
                locked=False,
                url=s.url,
                thumbnailUrl=s.thumbnail_url,
                sceneLabel=s.scene_label,
                provenanceMetadata=ProvenanceMetadata.model_validate(s.provenance),
                galleryOrder=i + 1,
            )
            for i, s in enumerate(scenes)
        ]
        images = DraftImageCollection(
            original=original,
            additionalOriginals=list(current.images.additionalOriginals),
            generated=generated,
        )
        category = extraction.category
        # Ensure category is one of the allowed literals — fall back if provider drifts.
        allowed = {
            "Jewellery · handmade",
            "Repairs · service",
            "Food · made to order",
            "Clothing · resale",
            "Beauty · service",
            "Creative · service",
            "Classes · booking",
            "General goods",
        }
        if category not in allowed:
            category = "General goods"

        return Draft(
            id=draft_id,
            images=images,
            title={"en": copy.title_en, "rw": copy.title_rw},
            description={"en": copy.description_en, "rw": copy.description_rw},
            price=price,
            category=category,
            stock=current.stock or 1,
            madeToOrder=current.madeToOrder,
            variants=copy.variants or list(current.variants),
            condition=extraction.condition_guess
            if extraction.condition_guess in {"new", "used-good", "used-fair"}
            else current.condition,
            leadTimeDays=current.leadTimeDays,
            weightGrams=current.weightGrams,
            courierEnabled=current.courierEnabled,
            pickupEnabled=current.pickupEnabled,
            coverImageId=original.id,
            sceneStyles=scene_styles,  # type: ignore[arg-type]
            aspectRatio=aspect_ratio,  # type: ignore[arg-type]
            createdAt=current.createdAt,
            updatedAt=now,
        )

    async def _write_draft_payload(
        self, draft: Draft, *, captions: dict[str, dict[str, str]] | None = None
    ) -> None:
        row = await self._session.get(DraftRow, draft.id)
        if row is None:
            return
        payload = draft.model_dump(mode="json")
        if captions:
            payload["_shareCaptions"] = captions
        row.payload = payload
        await self._session.flush()

    async def _persist_result(
        self,
        job: GenerationJobRow,
        result: AnalyseAndBuildResult,
        *,
        charged: bool,
        extras: dict[str, Any] | None = None,
    ) -> None:
        job.status = "succeeded" if result.outcome != "error" else "failed"
        job.charged_allowance = charged
        payload = result.model_dump(mode="json")
        if extras:
            payload["_meta"] = extras
        job.result_payload = payload
        if result.outcome == "error":
            job.error_message = result.message
        await self._session.flush()

    async def _emit(self, event: GenerationStreamEvent) -> None:
        if self._publish:
            await self._publish(event)

    async def _emit_stage(self, index: int) -> None:
        stage = GENERATION_STAGES[index]
        await self._emit(
            GenerationStageEvent(
                stageId=stage["id"],
                label=stage["label"],
                subLabel=stage["subLabel"],
                index=index,
                total=len(GENERATION_STAGES),
            )
        )
        await self._emit_progress(int((index / len(GENERATION_STAGES)) * 100))

    async def _emit_progress(self, progress: int) -> None:
        await self._emit(GenerationProgressEvent(progress=min(100, max(0, progress))))


def subject_key_for_token(token: str) -> str:
    return f"draft:{hash_token(token)}"
