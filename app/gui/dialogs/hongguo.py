"""Pick Hongguo dramas from the site's own rankings and categories."""
from app.core import hongguo_catalog as catalog
from app.gui.dialogs.dramabox import DramaBoxDialog


class HongguoDialog(DramaBoxDialog):
    """The DramaBox window with Hongguo's lists; the text field narrows what is loaded."""

    TITLE = "Browse Hongguo"
    SEARCH_HINT = "Filter the loaded titles…"
    NOTE = "Hongguo's website opens only the first few episodes of each drama to visitors."
    ADD_LABEL = "Add episodes"
    BROWSE_MODES = (
        ("hot", "Hot ranking"), ("real", "Live action"),
        ("comic", "Comic drama"), ("ai", "AI drama"),
    )
    LANGUAGES = ()

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.search_btn.hide()
        self.search_edit.textChanged.connect(lambda _text: self._filter())

    def _search(self):
        """Enter has nothing to send: the site refuses searches from programs."""

    def _browse(self, mode):
        self._fetch = lambda _lang, page: catalog.browse(mode, page)
        self._mark_mode(mode)
        self._load()

    def _on_loaded(self, request, result, error):
        super()._on_loaded(request, result, error)
        self._filter()

    def _filter(self):
        wanted = self.search_edit.text().strip().casefold()
        for row in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(row)
            hidden = wanted not in f"{item.text(0)} {item.text(1)}".casefold()
            item.setHidden(hidden)
            if hidden:
                item.setSelected(False)  # Never add a drama that is out of sight.
