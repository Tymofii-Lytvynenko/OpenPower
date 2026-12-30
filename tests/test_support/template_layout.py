"""Authored synthetic layout fixtures; no externally imported game UI assets."""

from src.client.ui.layouts.template_layout import TemplateComponent, TemplateRect


def component(
    path: str,
    *,
    parent: str = "",
    kind: str = "frame",
    rect: tuple[float, float, float, float],
) -> TemplateComponent:
    geometry = TemplateRect(*rect)
    return TemplateComponent(
        path=path,
        component_id=path.rsplit("/", 1)[-1],
        kind=kind,
        component_type=kind,
        parent=parent,
        order=0,
        sequence=0,
        z_order=None,
        rect=geometry,
        local_rect=geometry,
        anchor="top,left",
        text_token="",
        tooltip_token="",
        enabled=True,
        visible=True,
    )
