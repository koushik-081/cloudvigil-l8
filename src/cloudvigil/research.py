from typing import Protocol

from duckduckgo_search import DDGS

from cloudvigil.schemas import EvidenceItem


class EvidenceProvider(Protocol):
    def search_security_and_pricing(
        self, component: str, max_results: int = 3
    ) -> list[EvidenceItem]: ...


class DuckDuckGoEvidenceProvider:
    """Searches live web sources for CVE notices and pricing references."""

    def search_security_and_pricing(
        self, component: str, max_results: int = 3
    ) -> list[EvidenceItem]:
        query = f"{component} CVE security vulnerability pricing cloud"
        items: list[EvidenceItem] = []
        try:
            with DDGS() as ddgs:
                for row in ddgs.text(keywords=query, max_results=max_results):
                    url = (row.get("href") or "").strip()
                    if url:
                        items.append(
                            EvidenceItem(
                                title=(row.get("title") or url).strip(),
                                url=url,
                                snippet=(row.get("body") or "").strip()[:320],
                            )
                        )
        except Exception:  # noqa: BLE001
            return []
        return items