"""kabu STATION API (三菱UFJ eスマート証券) 用の DataStore とヘルパー。

このモジュールは fork 独自の実装であり、upstream への PR は想定していない
(pybotters のスコープは暗号資産取引所のため)。

他の取引所モデルと違い、auth.py / ws.py への自動認証の組み込みは行わない:
pybotters の自動認証は URL ホスト名で取引所を判定する (auth.py Hosts) が、
kabu STATION API のホストは localhost であり、グローバルな辞書に登録
できないため。認証は本モジュールのヘルパー関数 (issue_token /
register_symbols) で行う。

kabu STATION API の要点:
  - API サーバーはクラウドではなく、PC 上で起動中の kabu STATION アプリ
    (本番 localhost:18080 / 検証 localhost:18081)
  - トークンは kabu STATION の終了・再ログイン・再発行で失効する
    (実質、毎営業日再取得)
  - PUSH 配信は事前に PUT /register した銘柄のみ (REST/PUSH 合計50銘柄まで)
  - WebSocket 自体に認証はない。登録済み銘柄の Board (板) 全量
    スナップショットが更新のたびに流れてくる (GMO コイン型)

最重要の罠 (公式ドキュメント明記):
  Board の BidPrice / AskPrice は「本来の意味である『買気配』と『売気配』と
  逆になっております」。つまり BidPrice = 最良売気配 (ask),
  AskPrice = 最良買気配 (bid)。一方 Sell1-10 / Buy1-10 は素直に
  売気配10本 / 買気配10本。本モジュールの depth ストアは Sell*/Buy* から
  正規化するため、この罠の影響を受けない。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..store import DataStore, DataStoreCollection

if TYPE_CHECKING:
    from ..client import Client

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://localhost:18080/kabusapi"


class KabuStationAPIError(Exception):
    """kabu STATION API がエラー応答を返したときの例外"""


async def issue_token(
    client: Client, api_password: str, *, base_url: str = DEFAULT_BASE_URL
) -> str:
    """POST /token でAPIトークンを発行する。"""
    r = await client.fetch(
        "POST", f"{base_url}/token", json={"APIPassword": api_password}
    )
    if not isinstance(r.data, dict) or "Token" not in r.data:
        raise KabuStationAPIError(f"token issuance failed: {r.data}")
    return r.data["Token"]


async def register_symbols(
    client: Client,
    token: str,
    symbols: list[dict[str, Any]],
    *,
    base_url: str = DEFAULT_BASE_URL,
) -> dict[str, Any]:
    """PUT /register で PUSH 配信銘柄を登録する。

    symbols: [{"Symbol": "7203", "Exchange": 1}, ...] (Exchange 1=東証)
    """
    r = await client.fetch(
        "PUT",
        f"{base_url}/register",
        json={"Symbols": symbols},
        headers={"X-API-KEY": token},
    )
    if not isinstance(r.data, dict) or "RegistList" not in r.data:
        raise KabuStationAPIError(f"symbol registration failed: {r.data}")
    return r.data


class KabuStationDataStore(DataStoreCollection):
    """kabu STATION PUSH 配信の DataStoreCollection。

    - board: Board メッセージの生スナップショット (キー: Symbol)。
      CurrentPrice / TradingVolume / OverSellQty などはこちらから。
    - depth: Sell1-10 / Buy1-10 を正規化した10本板
      (キー: Symbol, side, level)。sorted() で bids/asks を取得できる。
    """

    def _init(self) -> None:
        self._create("board", datastore_class=Board)
        self._create("depth", datastore_class=Depth)

    def _onmessage(self, msg: Any, ws: Any = None) -> None:
        # PUSH 配信で流れてくるのは Board スキーマの JSON のみ
        if isinstance(msg, dict) and "Symbol" in msg:
            self.board._onmessage(msg)
            self.depth._onmessage(msg)
        else:
            logger.warning(msg)

    @property
    def board(self) -> "Board":
        return self._get("board", Board)

    @property
    def depth(self) -> "Depth":
        return self._get("depth", Depth)


class Board(DataStore):
    _KEYS = ["Symbol"]

    def _onmessage(self, item: dict[str, Any]) -> None:
        self._update([item])


class Depth(DataStore):
    _KEYS = ["Symbol", "side", "level"]

    def sorted(
        self, query: dict[str, Any] | None = None, limit: int | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        return self._sorted(
            item_key="side",
            item_asc_key="asks",
            item_desc_key="bids",
            sort_key="price",
            query=query,
            limit=limit,
        )

    def _onmessage(self, message: dict[str, Any]) -> None:
        symbol = message["Symbol"]
        rows: list[dict[str, Any]] = []
        # 罠回避: BidPrice/AskPrice ではなく Sell1-10 / Buy1-10 から組む。
        # Sell* = 売気配 (asks), Buy* = 買気配 (bids) で名前どおり。
        for prefix, side in (("Sell", "asks"), ("Buy", "bids")):
            for level in range(1, 11):
                entry = message.get(f"{prefix}{level}")
                if (
                    isinstance(entry, dict)
                    and entry.get("Price") is not None
                    and entry.get("Qty")  # 0 や None は板なし
                ):
                    rows.append(
                        {
                            "Symbol": symbol,
                            "side": side,
                            "level": level,
                            "price": entry["Price"],
                            "qty": entry["Qty"],
                        }
                    )
        # 全量スナップショット型: 前回の板を消して入れ替える
        self._find_and_delete({"Symbol": symbol})
        self._insert(rows)
