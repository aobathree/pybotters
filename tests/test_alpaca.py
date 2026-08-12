import pybotters
from pybotters.models.alpaca import AlpacaDataStore


def test_alpaca_export():
    assert pybotters.AlpacaDataStore is AlpacaDataStore


def test_control_messages_are_ignored():
    store = AlpacaDataStore()
    store._onmessage([{"T": "success", "msg": "connected"}])
    store._onmessage([{"T": "success", "msg": "authenticated"}])
    store._onmessage(
        [{"T": "subscription", "trades": ["BTC/USD"], "quotes": ["BTC/USD"]}]
    )
    assert len(store.trade) == 0
    assert len(store.quote) == 0
    assert len(store.orderbook) == 0


def test_trade_insert():
    store = AlpacaDataStore()
    store._onmessage(
        [
            {
                "T": "t",
                "S": "BTC/USD",
                "p": 63784.7,
                "s": 0.0001,
                "t": "2026-08-12T02:00:00.000000Z",
                "i": 1,
                "tks": "B",
            },
            {
                "T": "t",
                "S": "BTC/USD",
                "p": 63785.0,
                "s": 0.002,
                "t": "2026-08-12T02:00:01.000000Z",
                "i": 2,
                "tks": "S",
            },
        ]
    )
    trades = store.trade.find({"S": "BTC/USD"})
    assert len(trades) == 2
    assert trades[-1]["p"] == 63785.0


def test_quote_is_keyed_by_symbol():
    store = AlpacaDataStore()
    store._onmessage(
        [{"T": "q", "S": "BTC/USD", "bp": 63784.0, "ap": 63785.0, "t": "t1"}]
    )
    store._onmessage(
        [{"T": "q", "S": "BTC/USD", "bp": 63790.0, "ap": 63791.0, "t": "t2"}]
    )
    assert len(store.quote) == 1
    assert store.quote.get({"S": "BTC/USD"})["bp"] == 63790.0


def test_orderbook_snapshot_diff_delete_and_reset():
    store = AlpacaDataStore()

    # Initial message = snapshot
    store._onmessage(
        [
            {
                "T": "o",
                "S": "BTC/USD",
                "t": "t1",
                "b": [{"p": 63780.0, "s": 1.5}, {"p": 63779.0, "s": 2.0}],
                "a": [{"p": 63781.0, "s": 1.0}],
            }
        ]
    )
    book = store.orderbook.sorted({"S": "BTC/USD"})
    assert [row["p"] for row in book["bids"]] == [63780.0, 63779.0]
    assert [row["p"] for row in book["asks"]] == [63781.0]

    # Diff: update a level, delete a level with size 0
    store._onmessage(
        [
            {
                "T": "o",
                "S": "BTC/USD",
                "t": "t2",
                "b": [{"p": 63780.0, "s": 3.0}, {"p": 63779.0, "s": 0}],
                "a": [],
            }
        ]
    )
    book = store.orderbook.sorted({"S": "BTC/USD"})
    assert [(row["p"], row["s"]) for row in book["bids"]] == [(63780.0, 3.0)]

    # r=true resets the whole book
    store._onmessage(
        [
            {
                "T": "o",
                "S": "BTC/USD",
                "t": "t3",
                "r": True,
                "b": [{"p": 63700.0, "s": 1.0}],
                "a": [{"p": 63701.0, "s": 1.0}],
            }
        ]
    )
    book = store.orderbook.sorted({"S": "BTC/USD"})
    assert [row["p"] for row in book["bids"]] == [63700.0]
    assert [row["p"] for row in book["asks"]] == [63701.0]
    assert store.orderbook.timestamp == "t3"


def test_orderbook_multiple_symbols_are_isolated():
    store = AlpacaDataStore()
    store._onmessage(
        [
            {
                "T": "o",
                "S": "BTC/USD",
                "t": "t1",
                "b": [{"p": 63780.0, "s": 1.0}],
                "a": [],
            },
            {
                "T": "o",
                "S": "ETH/USD",
                "t": "t1",
                "b": [{"p": 4600.0, "s": 10.0}],
                "a": [],
            },
        ]
    )
    # A snapshot for one symbol must not clear the other symbol's book
    assert len(store.orderbook.find({"S": "BTC/USD"})) == 1
    assert len(store.orderbook.find({"S": "ETH/USD"})) == 1


def test_bar_update():
    store = AlpacaDataStore()
    store._onmessage(
        [
            {
                "T": "b",
                "S": "BTC/USD",
                "o": 63780.0,
                "c": 63785.0,
                "t": "2026-08-12T02:00:00Z",
            }
        ]
    )
    store._onmessage(
        [
            {
                "T": "u",
                "S": "BTC/USD",
                "o": 63780.0,
                "c": 63790.0,
                "t": "2026-08-12T02:00:00Z",
            }
        ]
    )
    assert len(store.bar) == 1
    assert store.bar.find()[0]["c"] == 63790.0


def test_error_message_is_logged(caplog):
    store = AlpacaDataStore()
    store._onmessage([{"T": "error", "code": 402, "msg": "auth failed"}])
    assert "auth failed" in caplog.text
