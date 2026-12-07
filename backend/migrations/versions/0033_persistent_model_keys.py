"""Persist private model credentials encrypted and bound to their configuration."""
from alembic import op
import sqlalchemy as sa

revision = '0033_persistent_model_keys'
down_revision = '0032_sales_analysis'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('image_configurations', sa.Column('encrypted_api_key', sa.Text(), nullable=False, server_default=''))


def downgrade():
    op.drop_column('image_configurations', 'encrypted_api_key')
