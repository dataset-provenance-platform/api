"""The three templates created at installation (Table 3.21)."""

from app.modules.licenses.schemas import LicenseTemplateCreation


def _unwrap(source: str) -> str:
    """Join the wrapped lines of each paragraph."""
    return "\n\n".join(" ".join(part.split()) for part in source.split("\n\n"))


_COMMON = _unwrap("""
1. Purpose. The dataset may be used only to train and evaluate models for the academic research
described in the approved access request, during the approved access period, and only through the
training templates installed on this platform.

2. Original data. The original dataset stays with its owner. The Researcher does not receive the
dataset, any part of it, or any prediction for an individual example, and must not try to rebuild
examples from a trained model.

3. Anonymity. The Researcher must not try to find out who owns the dataset, and the owner must not
try to find out who the Researcher is.

4. Attribution. Any work that uses the results must include the attribution statement shown with
the dataset. The statement names the dataset and a pseudonym, never a person.
""")

_CLOSING = _unwrap("""
7. Responsibility. The platform records the acceptance of this license. The Researcher is
responsible for following it after results have been downloaded.

8. No warranty. The dataset is described by its owner and is provided for research without any
warranty of accuracy or fitness.
""")

_PUBLISH = "5. Publication. Results, metrics and findings may be published."
_NO_PUBLISH = (
    "5. Publication. Results are for internal academic use, such as coursework or examination, "
    "and must not be published."
)
_SHARE = "6. Trained model. The trained model may be shared under the same conditions."
_NO_SHARE = "6. Trained model. The trained model must not be shared with anyone else."


def _template(
    code: str, name: str, summary: str, *, publish: bool, share: bool
) -> LicenseTemplateCreation:
    sections = (
        _COMMON,
        _PUBLISH if publish else _NO_PUBLISH,
        _SHARE if share else _NO_SHARE,
        _CLOSING,
    )
    return LicenseTemplateCreation(
        code=code,
        name=name,
        summary=summary,
        full_text="\n\n".join(sections),
        attribution_required=True,
        publication_permitted=publish,
        model_sharing_permitted=share,
    )


DEFAULT_TEMPLATES = (
    _template(
        "AR-ATTR",
        "Academic research with attribution",
        "Train for academic research and publish the results with attribution. The trained model "
        "stays with the Researcher.",
        publish=True,
        share=False,
    ),
    _template(
        "AR-OPEN",
        "Academic research, open results",
        "Train for academic research, publish the results and share the trained model, with "
        "attribution.",
        publish=True,
        share=True,
    ),
    _template(
        "AR-INT",
        "Academic research, internal use only",
        "Train for internal academic use only. Neither the results nor the trained model may be "
        "published or shared.",
        publish=False,
        share=False,
    ),
)
