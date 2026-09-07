"""Real stream queue/consumer lifecycle with the installed SDK's API shape.

The SDK manager is autospecced: these tests validate our calls and thread cleanup,
not Binance's WebSocket handshake or the SDK's internal networking thread.
"""

import threading
from types import SimpleNamespace
from unittest.mock import call, create_autospec

import pytest
from binance import ThreadedWebsocketManager

from adapters.market_data import binance_price_stream
from adapters.market_data.price_window import PriceWindow


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct", "combined-stream"])
def test_stream_consumes_aggtrade_and_stops_its_consumer(monkeypatch, wrapped):
    manager_factory = create_autospec(ThreadedWebsocketManager, spec_set=True)
    manager = manager_factory.return_value
    monkeypatch.setattr(binance_price_stream, "ThreadedWebsocketManager", manager_factory)
    window = PriceWindow()
    consumed = threading.Event()
    add_tick = window.add_tick

    def observe_tick(ts, price):
        add_tick(ts, price)
        consumed.set()

    monkeypatch.setattr(window, "add_tick", observe_tick)
    stream = binance_price_stream.BinancePriceStream(
        price_window=window,
        config=SimpleNamespace(main_pair="theusdt"),
    )
    consumer = None
    try:
        stream.ensure_running()
        stream.start()  # Repeated start must not create a second subscription.
        consumer = stream._consumer_thread
        manager_factory.assert_called_once_with(api_key="test-key", api_secret="test-secret")
        manager.start_aggtrade_socket.assert_called_once_with(
            callback=stream._aggtrade_callback,
            symbol="THEUSDT",
        )
        callback = manager.start_aggtrade_socket.call_args.kwargs["callback"]
        callback({"unexpected": "missing price"})
        tick = {"e": "aggTrade", "p": "12.345", "T": 1_700_000_000_125}
        callback({"stream": "theusdt@aggTrade", "data": tick} if wrapped else tick)
        assert consumed.wait(timeout=2), "Price consumer did not process the queued tick"
        assert window.snapshot() == [(1_700_000_000.125, 12.345)]
    finally:
        # Wake the queue wait so cleanup need not wait for its one-second timeout.
        stream.msg_queue.put_nowait({})
        stream.stop()

    assert consumer is not None and not consumer.is_alive()
    assert stream._consumer_thread is None
    assert stream.twm is None
    assert stream._running is False
    assert stream._stop_event.is_set()
    assert manager.method_calls == [
        call.start(),
        call.start_aggtrade_socket(callback=stream._aggtrade_callback, symbol="THEUSDT"),
        call.stop(),
    ]
    stream.stop()
    manager.stop.assert_called_once_with()


def test_full_price_queue_drops_excess_tick_without_blocking():
    stream = binance_price_stream.BinancePriceStream(
        price_window=PriceWindow(),
        config=SimpleNamespace(main_pair="THEUSDT"),
        queue_maxsize=1,
    )
    first = {"p": "1", "T": 1000}
    stream._aggtrade_callback(first)
    stream._aggtrade_callback({"p": "2", "T": 2000})

    assert stream.msg_queue.qsize() == 1
    assert stream.msg_queue.get_nowait() == first
