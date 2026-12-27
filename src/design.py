"""Shared visual language and original inline artwork for the two workspaces."""
import flet as ft

INK = "#123B39"
PINE = "#00665C"
MUTED = "#496462"
LINE = "#D5E3DE"
MINT = "#E2F5EC"
PAPER = "#FAFCF9"

_REPORT = """
<g transform="rotate(-11 57 52)">
 <rect x="22" y="11" width="63" height="83" rx="7" fill="#fff"/>
 <path fill="#FFBE71" d="M32 24h7v-7h7v7h7v7h-7v7h-7v-7h-7z"/>
 <path d="M60 24h14M60 31h9M33 48h41M33 57h24M33 66h17M33 75h12"/>
</g>
<path d="M87 80l17 17" stroke-width="11"/>
<path d="M88 81l16 16" stroke="#FFBE71" stroke-width="5"/>
<circle cx="73" cy="66" r="22" fill="#83DBBD"/>
<circle cx="73" cy="66" r="16" fill="#fff"/>
<path d="M64 67l6 6 12-14" stroke-width="4"/>
"""
_MEDICINE = """
<g transform="rotate(11 61 50)">
 <rect x="27" y="21" width="54" height="71" rx="11" fill="#fff"/>
 <rect x="29" y="10" width="50" height="16" rx="4" fill="#83DBBD"/>
 <path d="M39 14v7m10-7v7m10-7v7m10-7v7"/>
 <path d="M27 40h54v35H27z" fill="#FFCB86"/>
 <path d="M41 54h9v-9h8v9h9v8h-9v9h-8v-9h-9z" fill="#fff"/>
</g>
<g transform="rotate(40 87 76)">
 <rect x="75" y="51" width="24" height="50" rx="12" fill="#fff"/>
 <path d="M75 76v13a12 12 0 0 0 24 0V76z" fill="#83DBBD"/>
</g>
"""


def intro(medicines=False):
    art = _MEDICINE if medicines else _REPORT
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 110">
    <circle cx="60" cy="55" r="47" fill="#BCEBD8"/>
    <g stroke="{INK}" stroke-width="2.5" stroke-linejoin="round"
       stroke-linecap="round" fill="none">{art}
    <path d="M98 18v14m-7-7h14M9 67v10m-5-5h10"/></g></svg>"""
    title = "Medicines" if medicines else "Lab report"
    caption = ("Check each entry against your prescription before scheduling reminders."
               if medicines else "Compare your results with the ranges on your report.")
    return ft.Container(
        bgcolor=MINT, border_radius=20, padding=18,
        content=ft.Row(spacing=8, controls=[
            ft.Column(expand=True, spacing=6, controls=[
                ft.Text(title, size=27, weight=ft.FontWeight.W_700, color=INK),
                ft.Text(caption, size=15, color=INK),
            ]),
            ft.Image(src=svg, width=88, height=86, fit=ft.BoxFit.CONTAIN,
                     exclude_from_semantics=True),
        ]),
    )


def heading(text):
    return ft.Text(text, size=18, color=INK, weight=ft.FontWeight.W_600)


def note(text, icon=ft.Icons.INFO_OUTLINE_ROUNDED):
    return ft.Row(vertical_alignment=ft.CrossAxisAlignment.START, spacing=8, controls=[
        ft.Icon(icon, color=MUTED, size=18),
        ft.Text(text, size=14, color=MUTED, expand=True),
    ])


def action(label, icon, handler, *, secondary=False):
    button = ft.OutlinedButton if secondary else ft.Button
    return button(
        content=label, icon=icon, on_click=handler, width=float("inf"), height=52,
        style=ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=14), elevation=0,
            text_style=ft.TextStyle(size=16, weight=ft.FontWeight.W_600),
            padding=ft.Padding.symmetric(horizontal=10),
            bgcolor=ft.Colors.WHITE if secondary else PINE,
            color=PINE if secondary else ft.Colors.WHITE,
            side=ft.BorderSide(1, "#93B7AD") if secondary else None,
        ),
    )


def tools(sample, clear):
    return ft.Row(wrap=True, alignment=ft.MainAxisAlignment.SPACE_BETWEEN, controls=[
        ft.TextButton("Load sample", icon=ft.Icons.SCIENCE_OUTLINED, height=48, on_click=sample),
        ft.TextButton("Clear", icon=ft.Icons.RESTART_ALT_ROUNDED, height=48, on_click=clear),
    ])
