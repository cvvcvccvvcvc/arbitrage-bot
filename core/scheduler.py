import time

class Scheduler:
    def __init__(self, step=0.1):
        self.step = step

    def sleep_steped(self, seconds, stop_event):
        slept = 0.0
        while slept < seconds and not stop_event.is_set():
            remaining = seconds - slept
            chunk = min(self.step, remaining)
            time.sleep(chunk)
            slept += chunk

    def regular_delay(self, no_wait, long_wait, short_interval, long_interval, stop_event):
        if no_wait:
            pass
        elif long_wait:
            self.sleep_steped(long_interval, stop_event)
        else:
            self.sleep_steped(short_interval, stop_event)
            
        return False