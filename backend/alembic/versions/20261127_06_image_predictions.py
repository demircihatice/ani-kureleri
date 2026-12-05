"""Immutable image predictions and separate user feedback."""
from pathlib import Path
from alembic import op

revision='20261127_06'
down_revision='20261017_05'
branch_labels=None
depends_on=None

def upgrade():
    op.execute((Path(__file__).resolve().parents[2]/'sql/20261127_06_image_predictions_up.sql').read_text(encoding='utf-8'))

def downgrade():
    raise RuntimeError('Preserve prediction/feedback data; use a reviewed forward migration.')
