"""researchers' own models"""

import sqlalchemy as sa
from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

EVENTS = ('registerDataset', 'recordVersion', 'setDatasetStatus', 'recordDecision', 'recordJobEvent')


def allow_events(*events: str) -> None:
    op.drop_constraint(op.f('ck_blockchain_record_event'), 'blockchain_record', type_='check')
    names = ', '.join(f"'{event}'" for event in events)
    op.create_check_constraint(
        op.f('ck_blockchain_record_event'), 'blockchain_record', f'event IN ({names})'
    )


def upgrade() -> None:
    op.create_table('own_model',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('researcher_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('purpose', sa.String(length=500), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('layer_count', sa.Integer(), nullable=False),
    sa.Column('learned_numbers', sa.Integer(), nullable=False),
    sa.Column('starts_from', sa.Enum('Random values', 'Weights of the researcher', 'An earlier result', name='starts_from', native_enum=False, create_constraint=True, length=40), nullable=False),
    sa.Column('package', sa.LargeBinary(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint('(package IS NULL) = (deleted_at IS NOT NULL)', name=op.f('ck_own_model_erased_when_deleted')),
    sa.ForeignKeyConstraint(['researcher_id'], ['user_account.id'], name=op.f('fk_own_model_researcher_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_own_model')),
    sa.UniqueConstraint('fingerprint', name=op.f('uq_own_model_fingerprint'))
    )
    op.create_index('ix_own_model_researcher', 'own_model', ['researcher_id', 'created_at'], unique=False)
    op.create_index('uq_own_model_name', 'own_model', ['researcher_id', 'name'], unique=True, postgresql_where=sa.text('deleted_at IS NULL'))
    op.create_table('model_request',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('access_request_id', sa.Uuid(), nullable=False),
    sa.Column('own_model_id', sa.Uuid(), nullable=False),
    sa.Column('state', sa.Enum('Pending', 'Approved', 'Rejected', 'Closed', name='state', native_enum=False, create_constraint=True, length=40), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.Column('asked_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['access_request_id'], ['access_request.id'], name=op.f('fk_model_request_access_request_id')),
    sa.ForeignKeyConstraint(['own_model_id'], ['own_model.id'], name=op.f('fk_model_request_own_model_id')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_model_request'))
    )
    op.create_index('ix_model_request_access', 'model_request', ['access_request_id', 'asked_at'], unique=False)
    op.create_index(op.f('ix_model_request_own_model_id'), 'model_request', ['own_model_id'], unique=False)
    op.create_index('uq_model_request_pending', 'model_request', ['access_request_id'], unique=True, postgresql_where=sa.text("state = 'Pending'"))
    op.create_index('uq_model_request_approved', 'model_request', ['access_request_id', 'own_model_id'], unique=True, postgresql_where=sa.text("state = 'Approved'"))
    op.add_column('training_job', sa.Column('own_model_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f('fk_training_job_own_model_id'), 'training_job', 'own_model', ['own_model_id'], ['id'])
    op.create_index(op.f('ix_training_job_own_model_id'), 'training_job', ['own_model_id'], unique=False)
    allow_events(*EVENTS, 'recordModelDecision')


def downgrade() -> None:
    allow_events(*EVENTS)
    op.drop_index(op.f('ix_training_job_own_model_id'), table_name='training_job')
    op.drop_constraint(op.f('fk_training_job_own_model_id'), 'training_job', type_='foreignkey')
    op.drop_column('training_job', 'own_model_id')
    op.drop_table('model_request')
    op.drop_table('own_model')
