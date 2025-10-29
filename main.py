from utils import fetch_price_binance, fetch_price_graph, fetch_all_prices, fetch_particular_prices, check_trading_possibility, trade
import signal
import time
import requests

STOP = False
def handle_sigint(signum, frame):
    global STOP
    STOP = True
signal.signal(signal.SIGINT, handle_sigint)
signal.signal(signal.SIGTERM, handle_sigint)

def main():
    interval = 5
    while not STOP:
        try:
            pair_info = fetch_all_prices()
            for pair, details in pair_info.items():
                res = check_trading_possibility(pair, details)
                if res:
                    pass#trade(pair, details)

        except requests.HTTPError as e:
            print(f"HTTP error: {e} (will retry in {interval}s)")
        except requests.RequestException as e:
            print(f"Network error: {e} (will retry in {interval}s)")
        except Exception as e:
            print(f"Unexpected error: {e} (will retry in {interval}s)")

        slept = 0.0
        step = 0.1
        while slept < interval and not STOP:
            time.sleep(min(step, interval - slept))
            slept += step

    print("Stopped.")

if __name__ == "__main__":
    main()