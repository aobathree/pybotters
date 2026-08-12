"""KabuStationDataStore のユニットテスト。

PUSH 配信の Board メッセージは公式 OpenAPI 仕様の例 (5401) をベースに
した合成データ。立会時間外・API 契約前でもデータ処理ロジックを検証できる。
"""

from pybotters.models.kabusapi import KabuStationDataStore


def make_board_message(**overrides):
    """公式仕様の Board 例をベースにした PUSH メッセージを生成する。

    注意: 公式仕様どおり BidPrice = 最良[売]気配 / AskPrice = 最良[買]気配
    という逆転があるため、Sell1 = BidPrice / Buy1 = AskPrice になっている。
    """
    msg = {
        "Symbol": "5401",
        "SymbolName": "日本製鉄",
        "Exchange": 1,
        "ExchangeName": "東証プ",
        "CurrentPrice": 2408.0,
        "CurrentPriceTime": "2026-08-13T09:15:00+09:00",
        "TradingVolume": 4571500.0,
        "VWAP": 2394.4262,
        # ここが有名な罠: BidPrice は「売」気配
        "BidQty": 100.0,
        "BidPrice": 2408.5,
        "AskQty": 200.0,
        "AskPrice": 2407.5,
        "OverSellQty": 974900.0,
        "UnderBuyQty": 756000.0,
    }
    # 売気配 10 本 (Sell1 が最良 = 一番安い売り)
    for i in range(1, 11):
        msg[f"Sell{i}"] = {"Price": 2408.5 + 0.5 * (i - 1), "Qty": 100.0 * i}
    # 買気配 10 本 (Buy1 が最良 = 一番高い買い)
    for i in range(1, 11):
        msg[f"Buy{i}"] = {"Price": 2407.5 - 0.5 * (i - 1), "Qty": 200.0 * i}
    msg.update(overrides)
    return msg


def test_board_snapshot_is_stored_by_symbol():
    store = KabuStationDataStore()
    store._onmessage(make_board_message())
    board = store.board.get({"Symbol": "5401"})
    assert board["CurrentPrice"] == 2408.0
    assert board["SymbolName"] == "日本製鉄"

    # 同一銘柄の次のスナップショットで上書きされる (増殖しない)
    store._onmessage(make_board_message(CurrentPrice=2409.0))
    assert len(store.board) == 1
    assert store.board.get({"Symbol": "5401"})["CurrentPrice"] == 2409.0


def test_depth_normalizes_sell_buy_ladders():
    store = KabuStationDataStore()
    store._onmessage(make_board_message())

    book = store.depth.sorted({"Symbol": "5401"})
    assert len(book["asks"]) == 10
    assert len(book["bids"]) == 10

    # 最良売気配 2408.5 / 最良買気配 2407.5 (BidPrice/AskPrice の逆転に
    # 惑わされず、Sell*/Buy* から正しい向きで組めていること)
    assert book["asks"][0]["price"] == 2408.5
    assert book["bids"][0]["price"] == 2407.5
    # 並び順: asks は昇順、bids は降順
    assert book["asks"][-1]["price"] == 2408.5 + 0.5 * 9
    assert book["bids"][-1]["price"] == 2407.5 - 0.5 * 9


def test_depth_snapshot_replaces_previous_board():
    store = KabuStationDataStore()
    store._onmessage(make_board_message())

    # 2回目のスナップショットで板が薄くなった (3本しかない)
    second = make_board_message()
    for i in range(4, 11):
        second[f"Sell{i}"] = {"Price": None, "Qty": None}
        second[f"Buy{i}"] = {"Price": None, "Qty": None}
    store._onmessage(second)

    book = store.depth.sorted({"Symbol": "5401"})
    assert len(book["asks"]) == 3  # 古い 4-10 本目が残っていない
    assert len(book["bids"]) == 3


def test_multiple_symbols_are_isolated():
    store = KabuStationDataStore()
    store._onmessage(make_board_message())
    store._onmessage(make_board_message(Symbol="7203", SymbolName="トヨタ自動車"))

    assert len(store.board) == 2
    assert len(store.depth.find({"Symbol": "5401"})) == 20
    assert len(store.depth.find({"Symbol": "7203"})) == 20

    # 片方の更新がもう片方を消さない
    store._onmessage(make_board_message(Symbol="7203"))
    assert len(store.depth.find({"Symbol": "5401"})) == 20


def test_non_board_message_is_ignored():
    store = KabuStationDataStore()
    store._onmessage({"IsOK": True})  # Symbol キーなし
    assert len(store.board) == 0
    assert len(store.depth) == 0
