# import logging

# def setup_logger():
#     logger = logging.getLogger("arb")
#     logger.setLevel(logging.INFO)

#     # консольный вывод
#     console_handler = logging.StreamHandler()
#     console_handler.setFormatter(logging.Formatter("%(asctime)s - %(message)s", "%H:%M:%S"))
#     logger.addHandler(console_handler)

#     # не дублировать в root
#     logger.propagate = False
#     return logger
from loguru import logger