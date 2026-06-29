"""FlAgent FastAPI 服务层。

在 ``flagent.core`` 之上提供 HTTP / SSE 接口，core 基本不改动。
对外入口： ``flagent.server.app:app``。
"""

__all__ = ["create_app"]


def __getattr__(name: str):  # 延迟导入，避免循环依赖与可选依赖在导入期报错
    if name == "create_app":
        from .app import create_app

        return create_app
    raise AttributeError(name)
