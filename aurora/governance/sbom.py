"""Structural checks for a supplied CycloneDX component inventory."""

from .integrity import parse_json_object


def is_cyclonedx(data: str | bytes) -> bool:
    try:
        document = parse_json_object(data.decode("utf-8") if isinstance(data, bytes) else data)
    except (ValueError, TypeError, RecursionError):
        return False
    version = document.get("version", 1)
    return (
        document.get("bomFormat") == "CycloneDX"
        and isinstance(document.get("specVersion"), str)
        and bool(document["specVersion"].strip())
        and type(version) is int
        and version > 0
        and isinstance(document.get("components"), list)
        and all(
            isinstance(component, dict)
            and isinstance(component.get("name"), str)
            and bool(component["name"].strip())
            and isinstance(component.get("type"), str)
            and bool(component["type"].strip())
            for component in document["components"]
        )
    )
