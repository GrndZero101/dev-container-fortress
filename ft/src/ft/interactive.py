"""Terminal selectors for host targets and bootstrap options."""

from __future__ import annotations

import typer

from ft import common
from ft.models import (
    HostTargetDefinition,
)


def interactive_select_host_targets(
    targets: list[HostTargetDefinition],
) -> list[HostTargetDefinition]:
    """Interactively select one or more host targets with prompt-toolkit."""
    if not targets:
        return []
    items = []
    for target in targets:
        detail = target.kind
        if target.tags:
            detail = f"{detail} | {', '.join(target.tags)}"
        items.append((target.name, detail, " ".join([target.kind, *target.tags])))
    selected = interactive_multi_select(
        items, title="Dev Fortress Target Selector", noun="targets"
    )
    if not selected:
        raise typer.Exit(code=1)
    selected_lookup = set(selected)
    return [target for target in targets if target.name in selected_lookup]


def interactive_multi_select(
    items: list[tuple[str, str, str]],
    *,
    title: str,
    noun: str,
    preselected: tuple[str, ...] = (),
    allow_empty: bool = False,
) -> list[str] | None:
    """Run a filterable prompt-toolkit checkbox picker.

    Args:
        items: ``(key, detail, search_text)`` rows; the key is shown and returned.
        title: Header text.
        noun: Plural item name for the empty-filter message.
        preselected: Keys checked when the picker opens.
        allow_empty: Whether Enter with nothing checked returns no keys. When
            false, Enter checks the row under the cursor instead.

    Returns:
        The checked keys in ``items`` order, or ``None`` when cancelled.

    Raises:
        typer.BadParameter: Without an interactive terminal or prompt-toolkit.
    """
    if not common.interactive_terminal():
        raise typer.BadParameter(
            "--interactive requires an interactive terminal",
            param_hint="--interactive",
        )
    try:
        from prompt_toolkit.application import Application
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import HSplit, Layout, Window
        from prompt_toolkit.layout.controls import FormattedTextControl
        from prompt_toolkit.styles import Style
        from prompt_toolkit.widgets import TextArea
    except ImportError as error:
        raise typer.BadParameter(
            "prompt-toolkit is not installed; run `uv sync` first",
            param_hint="--interactive",
        ) from error

    selected_names: set[str] = set(preselected)
    cursor_index = 0
    query_field = TextArea(
        text="",
        multiline=False,
        prompt=[("class:prompt.label", "filter"), ("class:prompt.sep", "> ")],
        focus_on_click=True,
        style="class:prompt.input",
    )
    selector_style = Style.from_dict(
        {
            "frame.title": "bold #8be9fd",
            "frame.subtitle": "#6272a4",
            "prompt.label": "bold #50fa7b",
            "prompt.sep": "bold #8be9fd",
            "prompt.input": "#f8f8f2 bg:#1f2335",
            "divider": "#3b4261",
            "pointer": "bold #8be9fd",
            "checkbox.on": "bold #50fa7b",
            "checkbox.off": "#6272a4",
            "item.name": "bold #f8f8f2",
            "item.meta": "#a9b1d6",
            "item.count": "#7aa2f7",
            "item.empty": "#6272a4 italic",
            "item.active.pointer": "bold #1f2335 bg:#7aa2f7",
            "item.active.checkbox.on": "bold #1f2335 bg:#7aa2f7",
            "item.active.checkbox.off": "bold #1f2335 bg:#7aa2f7",
            "item.active.name": "bold #1f2335 bg:#7aa2f7",
            "item.active.meta": "#1f2335 bg:#7aa2f7",
            "footer": "#6272a4",
            "footer.key": "bold #8be9fd",
        }
    )

    def filtered_items() -> list[tuple[str, str, str]]:
        query = query_field.text.strip().lower()
        if not query:
            return items
        return [
            item
            for item in items
            if query in item[0].lower() or query in item[2].lower()
        ]

    def clamp_cursor() -> None:
        nonlocal cursor_index
        matches = filtered_items()
        if not matches:
            cursor_index = 0
            return
        cursor_index = max(0, min(cursor_index, len(matches) - 1))

    def render_items() -> list[tuple[str, str]]:
        matches = filtered_items()
        if not matches:
            return [
                ("class:item.empty", f"  no {noun} match the current filter"),
            ]

        fragments: list[tuple[str, str]] = []
        for index, (key, detail, _) in enumerate(matches):
            is_active = index == cursor_index
            pointer = ">" if is_active else " "
            checkbox = "[x]" if key in selected_names else "[ ]"
            prefix = "item.active" if is_active else "item"
            checkbox_style = "checkbox.on" if key in selected_names else "checkbox.off"
            fragments.extend(
                [
                    (f"class:{prefix}.pointer", f"{pointer} "),
                    (f"class:{prefix}.{checkbox_style}", f"{checkbox} "),
                    (f"class:{prefix}.name", key),
                    (f"class:{prefix}.meta", f"  {detail}\n"),
                ]
            )
        return fragments

    def render_header() -> list[tuple[str, str]]:
        return [
            ("class:frame.title", title),
            (
                "class:frame.subtitle",
                f"  {len(filtered_items())}/{len(items)} visible",
            ),
        ]

    def render_footer() -> list[tuple[str, str]]:
        return [
            ("class:footer.key", "Up/Down"),
            ("class:footer", " move  "),
            ("class:footer.key", "Space"),
            ("class:footer", " toggle  "),
            ("class:footer.key", "Enter"),
            ("class:footer", " confirm  "),
            ("class:footer.key", "Esc"),
            ("class:footer", " cancel"),
        ]

    instructions = Window(
        FormattedTextControl(render_header),
        height=1,
    )
    result_window = Window(
        FormattedTextControl(render_items),
        always_hide_cursor=True,
    )
    footer = Window(
        FormattedTextControl(render_footer),
        height=1,
    )

    kb = KeyBindings()

    @kb.add("up")
    @kb.add("k")
    def _move_up(event: object) -> None:
        nonlocal cursor_index
        if filtered_items():
            cursor_index = max(0, cursor_index - 1)

    @kb.add("down")
    @kb.add("j")
    def _move_down(event: object) -> None:
        nonlocal cursor_index
        matches = filtered_items()
        if matches:
            cursor_index = min(len(matches) - 1, cursor_index + 1)

    @kb.add("space")
    def _toggle_current(event: object) -> None:
        matches = filtered_items()
        if not matches:
            return
        key = matches[cursor_index][0]
        if key in selected_names:
            selected_names.remove(key)
        else:
            selected_names.add(key)

    @kb.add("enter")
    def _accept(event: object) -> None:
        matches = filtered_items()
        if not selected_names and not allow_empty:
            if not matches:
                return
            selected_names.add(matches[cursor_index][0])
        event.app.exit(result=[key for key, _, _ in items if key in selected_names])

    @kb.add("escape")
    @kb.add("c-c")
    def _cancel(event: object) -> None:
        event.app.exit(result=None)

    @query_field.buffer.on_text_changed.add_handler
    def _on_text_changed(_: object) -> None:
        clamp_cursor()

    layout = Layout(
        HSplit(
            [
                instructions,
                query_field,
                Window(height=1, char="-", style="class:divider"),
                result_window,
                Window(height=1, char="-", style="class:divider"),
                footer,
            ]
        ),
        focused_element=query_field,
    )
    app = Application(
        layout=layout,
        key_bindings=kb,
        style=selector_style,
        full_screen=False,
        mouse_support=False,
        refresh_interval=0.1,
    )
    return app.run()


def interactive_select_single_host_target(
    targets: list[HostTargetDefinition], *, command_name: str
) -> HostTargetDefinition:
    """Interactively resolve exactly one host target for one command."""
    resolved_targets = interactive_select_host_targets(targets)
    if len(resolved_targets) == 1:
        return resolved_targets[0]
    raise typer.BadParameter(
        f"{command_name} requires exactly one target, but interactive selection "
        f"returned {len(resolved_targets)} targets",
        param_hint="--interactive",
    )
