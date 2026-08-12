from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..store import DataStore, DataStoreCollection

if TYPE_CHECKING:
    from ..typedefs import Item
    from ..ws import ClientWebSocketResponse

logger = logging.getLogger(__name__)


class AlpacaDataStore(DataStoreCollection):
    """Alpaca の DataStoreCollection クラス (Market Data Stream)

    https://docs.alpaca.markets/docs/streaming-market-data
    """

    def _init(self) -> None:
        self._create("trade", datastore_class=Trade)
        self._create("quote", datastore_class=Quote)
        self._create("bar", datastore_class=Bar)
        self._create("orderbook", datastore_class=OrderBook)

    def _onmessage(self, msg, ws: ClientWebSocketResponse | None = None) -> None:
        # Messages arrive as arrays; data points may be batched.
        if isinstance(msg, dict):
            msg = [msg]
        for item in msg:
            message_type = item.get("T")
            if message_type == "t":
                self.trade._onmessage(item)
            elif message_type == "q":
                self.quote._onmessage(item)
            elif message_type in ("b", "d", "u"):
                self.bar._onmessage(item)
            elif message_type == "o":
                self.orderbook._onmessage(item)
            elif message_type == "error":
                logger.warning(item)

    @property
    def trade(self) -> "Trade":
        """trades channel.

        https://docs.alpaca.markets/docs/real-time-crypto-pricing-data#trades
        """
        return self._get("trade", Trade)

    @property
    def quote(self) -> "Quote":
        """quotes channel.

        https://docs.alpaca.markets/docs/real-time-crypto-pricing-data#quotes
        """
        return self._get("quote", Quote)

    @property
    def bar(self) -> "Bar":
        """bars/dailyBars/updatedBars channel.

        https://docs.alpaca.markets/docs/real-time-crypto-pricing-data#bars
        """
        return self._get("bar", Bar)

    @property
    def orderbook(self) -> "OrderBook":
        """orderbooks channel.

        https://docs.alpaca.markets/docs/real-time-crypto-pricing-data#orderbooks
        """
        return self._get("orderbook", OrderBook)


class Trade(DataStore):
    _MAXLEN = 99999

    def _onmessage(self, item: Item) -> None:
        self._insert([item])


class Quote(DataStore):
    _KEYS = ["S"]

    def _onmessage(self, item: Item) -> None:
        self._update([item])


class Bar(DataStore):
    _KEYS = ["S", "t"]

    def _onmessage(self, item: Item) -> None:
        self._update([item])


class OrderBook(DataStore):
    _KEYS = ["S", "side", "p"]

    def _init(self) -> None:
        self.timestamp: str | None = None
        self._snapshots: set[str] = set()

    def sorted(
        self, query: Item | None = None, limit: int | None = None
    ) -> dict[str, list[Item]]:
        return self._sorted(
            item_key="side",
            item_asc_key="asks",
            item_desc_key="bids",
            sort_key="p",
            query=query,
            limit=limit,
        )

    def _onmessage(self, item: Item) -> None:
        symbol = item["S"]
        # r=true indicates the message contains the whole server-side
        # orderbook. The first message after subscribing is also a snapshot.
        if item.get("r") or symbol not in self._snapshots:
            self._delete(self.find({"S": symbol}))
            self._snapshots.add(symbol)
        for side_key, side in (("b", "bids"), ("a", "asks")):
            for row in item.get(side_key) or ():
                if row["s"]:
                    self._update(
                        [
                            {
                                "S": symbol,
                                "side": side,
                                "p": row["p"],
                                "s": row["s"],
                            }
                        ]
                    )
                else:
                    self._delete([{"S": symbol, "side": side, "p": row["p"]}])
        self.timestamp = item.get("t")
