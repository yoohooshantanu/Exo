"""rename star luminosity parameter to log10_luminosity_solar

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-11-28 17:45:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'd4e5f6a7b8c9'
down_revision = 'c3d4e5f6a7b8'
branch_labels = None
depends_on = None

def upgrade() -> None:
    # Rename luminosity_solar in star_parameters to log10_luminosity_solar
    # Note: habitability_scores.luminosity_solar is linear and is NOT renamed.
    op.execute("""
        UPDATE star_parameters
        SET param_name = 'log10_luminosity_solar',
            unit = 'log10(solar_luminosities)'
        WHERE param_name = 'luminosity_solar';
    """)

def downgrade() -> None:
    op.execute("""
        UPDATE star_parameters
        SET param_name = 'luminosity_solar',
            unit = 'solar_luminosities'
        WHERE param_name = 'log10_luminosity_solar';
    """)
