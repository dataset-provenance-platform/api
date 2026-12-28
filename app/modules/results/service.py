import uuid
from pathlib import Path
from typing import Any

from app.core.context import Context
from app.core.errors import Conflict, NotFound
from app.core.hashing import sha256_hex
from app.core.states import JobState
from app.modules.audit.actions import Action
from app.modules.jobs.models import TrainingJob
from app.modules.licenses.service import describe as describe_license
from app.modules.own_models.package import read_result
from app.modules.own_models.pytorch_code import write_code
from app.modules.results.schemas import DatasetLicenseView, ResultView


class ResultService:
    """Trained models and their metrics (3.2.13)."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._folder = Path(context.settings.artifact_dir)

    def store_model(self, job: TrainingJob, model: bytes) -> tuple[str, str]:
        """Save the model file and return its name and SHA-256 hash (FR-104).

        The file of an own model contains its design, so it is stored encrypted (OM-07).
        """
        self._folder.mkdir(parents=True, exist_ok=True)
        name = f"{job.id}.npz"
        content = model
        if job.own_model_id:
            name += ".encrypted"
            content = self._context.container.model_box.seal(model, name)
        partial = self._folder / f"{name}.partial"
        partial.write_bytes(content)
        partial.replace(self._folder / name)
        return name, sha256_hex(model)

    def read_model(self, job: TrainingJob) -> bytes:
        path = self._folder / (job.model_file or "")
        if not job.model_file or not path.is_file():
            raise NotFound("The model file is no longer stored.")
        content = path.read_bytes()
        if job.own_model_id:
            return self._context.container.model_box.open(content, path.name)
        return content

    def view(self, job_id: uuid.UUID) -> ResultView:
        job = self._completed(job_id)
        result, services = job.result or {}, self._context.services
        licenses = []
        for item in services.jobs.participants(job):
            request = services.requests.get(item.request_id)
            version = services.datasets.version(request.dataset_version_id)
            licenses.append(
                DatasetLicenseView(
                    dataset_title=item.dataset_title,
                    dataset_version_no=item.dataset_version_no,
                    owner_pseudonym=item.owner_pseudonym,
                    license=describe_license(version.license),
                )
            )
        return ResultView(
            job_id=job.id,
            mode=job.mode,
            state=job.state,
            completed_at=job.ended_at,
            accuracy=result["accuracy"],
            macro_f1=result["macroF1"],
            loss=result["loss"],
            training_seconds=result["trainingSeconds"],
            training_examples=result["trainingExamples"],
            validation_examples=result["validationExamples"],
            split_seed=result["splitSeed"],
            communication_bytes=result.get("communicationBytes"),
            safeguards=result.get("safeguards", "None"),
            result_hash=job.result_hash or "",
            metrics=services.jobs.metrics(job),
            licenses=licenses,
            own_model=services.own_models.reference(job.own_model_id),
        )

    def download_model(self, job_id: uuid.UUID) -> bytes:
        content = self.read_model(self._completed(job_id))
        self._context.services.audit.record(Action.MODEL_DOWNLOAD, target=str(job_id))
        return content

    def code(self, job_id: uuid.UUID) -> str:
        """PyTorch code that loads the model file and gives the same answers (OM-17)."""
        job = self._completed(job_id)
        design = read_result(self.read_model(job))[0] if job.own_model_id else None
        return write_code(job.template_id, design)

    def download_metrics(self, job_id: uuid.UUID) -> dict[str, Any]:
        """The metrics file: aggregate values only (FR-103a, NFR-SEC-008)."""
        view = self.view(job_id)
        job = self._context.services.jobs.get(job_id)
        self._context.services.audit.record(Action.METRICS_DOWNLOAD, target=str(job_id))
        metrics = view.model_dump(mode="json", by_alias=True, exclude={"licenses"})
        return metrics | {
            "template": {"id": job.template_id, "version": job.template_version},
            "hyperparameters": job.hyperparameters,
            "datasets": [
                {
                    "title": item.dataset_title,
                    "version": item.dataset_version_no,
                    "ownerPseudonym": item.owner_pseudonym,
                    "licenseReference": item.license.license_reference,
                    "attribution": item.license.attribution_statement,
                }
                for item in view.licenses
            ],
        }

    def _completed(self, job_id: uuid.UUID) -> TrainingJob:
        job = self._context.services.jobs.get_own(job_id)
        if job.state is not JobState.COMPLETED:
            raise Conflict(
                f"This job is {job.state}. Results are available only for Completed jobs.",
                code="job_not_completed",
            )
        return job
