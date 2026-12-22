"""The panel page as the agent serves it, for tests that read its markup."""

from armlab.web import page


def html() -> str:
    return page.render()
