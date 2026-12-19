"""Chart composition shared by the section pages and the landing-page widgets.

Each module turns a shared service's output into SVG charts (dashboard/charts.py) plus the legend that goes
with them. The section routers and dashboard/widgets/registry.py both call these, so a chart pinned to the
landing page is drawn by exactly the same code as on its own page. Presentation only: no rules, no SQL.
"""
