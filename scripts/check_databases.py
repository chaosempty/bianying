"""Read-only connection checks for the local Compose stack."""
from time import monotonic, sleep

from neo4j.exceptions import AuthError
from pymilvus import MilvusClient
from redis import Redis

from app.core.config import settings
from app.knowledge.graph import KnowledgeGraph


def ping_redis():
    with Redis(host="127.0.0.1", port=settings.REDIS_PORT,
               socket_connect_timeout=2, socket_timeout=2) as client:
        if not client.ping():
            raise ConnectionError("Redis PING")


def query_neo4j():
    graph = KnowledgeGraph()
    try:
        with graph.driver.session(database="neo4j") as session:
            if session.run("RETURN 1 AS ready").single(strict=True)["ready"] != 1:
                raise ConnectionError("Neo4j RETURN 1")
    finally:
        graph.close()


def query_milvus():
    client = MilvusClient(uri="http://127.0.0.1:19538", timeout=4)
    try:
        client.list_collections(timeout=4)
    finally:
        client.close()


def wait_ready(name, check, deadline):
    waiting = False
    while True:
        try:
            check()
        except (AuthError, ValueError):
            raise SystemExit(f"{name} 配置或鉴权失败，请检查 docs/setup.md。") from None
        except Exception as exc:
            # 各数据库驱动的连接异常不同，只展示异常类型，避免打印凭据。
            if monotonic() >= deadline:
                raise SystemExit(f"{name} 连接失败（{type(exc).__name__}），请检查容器日志。") from None
            if not waiting:
                print(f"等待 {name} 完成初始化…")
                waiting = True
            sleep(2)
        else:
            print(f"{name} 连接正常")
            return


def main():
    deadline = monotonic() + 90
    wait_ready(f"Redis :{settings.REDIS_PORT}", ping_redis, deadline)
    if not settings.REDIS_ENABLED:
        print("提示：请在 .env 设置 REDIS_ENABLED=true 以启用短期缓存和聊天中的媒体工具。")
    wait_ready("Neo4j :17687", query_neo4j, deadline)
    wait_ready("Milvus :19538", query_milvus, deadline)


if __name__ == "__main__":
    main()
