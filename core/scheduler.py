import time
from loguru import logger
class Scheduler:
    def __init__(self, config, step=0.1):
        self.step = step
        self.config = config

    def sleep_steped(self, seconds, stop_event):
        slept = 0.0
        while slept < seconds and not stop_event.is_set():
            remaining = seconds - slept
            chunk = min(self.step, remaining)
            time.sleep(chunk)
            slept += chunk

    def regular_delay(self, no_wait, long_wait, short_wait, stop_event):
        if no_wait:
            logger.info(f'BREAK: 2 sec (min)')
            self.sleep_steped(2, stop_event)
        elif long_wait:
            logger.info(f'BREAK: {self.config.long_interval} sec')
            self.sleep_steped(self.config.long_interval, stop_event)
        elif short_wait:
            logger.info(f'BREAK: {self.config.short_interval} sec')
            self.sleep_steped(self.config.short_interval, stop_event)
        else:
            logger.info(f'BREAK: {self.config.interval} sec')
            self.sleep_steped(self.config.interval, stop_event)
            
        return False, False # no_wait, short_wait