"""Enable RLS on shop-scoped tables (defense-in-depth).

Revision ID: 0007_rls
Revises: 0006_buyer
Create Date: 2026-08-11

When `app.shop_id` GUC is set (dashboard/shop session), rows are filtered to that shop.
When unset (buyer public / migrations / tests), policies allow access so existing flows work.
FORCE ROW LEVEL SECURITY ensures even the table owner is subject to policies.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_rls"
down_revision: str | None = "0006_buyer"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SHOP_TABLES = (
    "orders",
    "order_events",
    "ledger_entries",
    "payouts",
    "notifications",
    "boost_campaigns",
    "product_views",
    "products",
    "publish_jobs",
    "share_checklists",
)


def upgrade() -> None:
    for table in SHOP_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS shop_isolation ON {table}")
        op.execute(
            f"""
            CREATE POLICY shop_isolation ON {table}
            USING (
              nullif(current_setting('app.shop_id', true), '') IS NULL
              OR shop_id = current_setting('app.shop_id', true)
            )
            WITH CHECK (
              nullif(current_setting('app.shop_id', true), '') IS NULL
              OR shop_id = current_setting('app.shop_id', true)
            )
            """
        )


def downgrade() -> None:
    for table in SHOP_TABLES:
        op.execute(f"DROP POLICY IF EXISTS shop_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
