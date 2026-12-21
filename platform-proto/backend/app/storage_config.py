"""Storage-config resolution + safe serialization helpers."""
from .config import settings
from .crypto import decrypt_secret
from .models import Project, StorageConfig


def effective_storage_config(db, project_id=None):
    """Resolve project default -> global default -> None (env defaults)."""
    if project_id is not None:
        project = db.get(Project, project_id)
        if project is not None and project.default_storage_config_id:
            cfg = db.get(StorageConfig, project.default_storage_config_id)
            if cfg is not None:
                return cfg
    return (
        db.query(StorageConfig)
        .filter(StorageConfig.scope == "global", StorageConfig.is_default.is_(True))
        .order_by(StorageConfig.id)
        .first()
    )


def annotation_bucket(config):
    return config.bucket if config is not None else settings.annotation_bucket


def raw_bucket(config):
    if config is not None and config.raw_bucket:
        return config.raw_bucket
    return settings.source_bucket


def qa_bucket(config):
    if config is not None and config.qa_bucket:
        return config.qa_bucket
    return settings.qa_bucket


def storage_config_dict(config, include_endpoint=True):
    """Public representation: NEVER includes the secret key (or ciphertext)."""
    data = {
        "id": config.id,
        "name": config.name,
        "bucket": config.bucket,
        "raw_bucket": raw_bucket(config),
        "qa_bucket": qa_bucket(config),
        "access_key": config.access_key,
        "region": config.region,
        "scope": config.scope,
        "project_id": config.project_id,
        "is_default": bool(config.is_default),
        "has_secret": bool(config.secret_key_encrypted),
        "secret_key_set": bool(config.secret_key_encrypted),
        "created_by": config.created_by,
        "created_at": config.created_at.isoformat() if config.created_at else None,
        "updated_at": config.updated_at.isoformat() if config.updated_at else None,
    }
    if include_endpoint:
        data["endpoint"] = config.endpoint
        data["public_endpoint"] = config.public_endpoint
    return data


def config_buckets_for_annotation_bucket(config, bucket):
    """Find a config that owns a given annotation bucket (for QA jobs)."""
    return config is not None and config.bucket == bucket


def decrypt_for_test(config):
    return decrypt_secret(config.secret_key_encrypted)
