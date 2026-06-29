from loguru import logger
import traceback

def trace_error(e: Exception):
    logger.error("出现了错误!")
    logger.error(f"异常类型: {type(e)}")
    logger.error(f"异常内容: {e}")
    logger.error("完整堆栈:\n" + traceback.format_exc())
    logger.error(f"run_loop发生错误:{e}")