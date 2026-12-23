from dotenv import dotenv_values
from neo4j import GraphDatabase

from app.knowledge.experiments import KB


IMPORT = """
UNWIND $rows AS r
MERGE (p:BYPaper {id: r.paper_id})
SET p.title = r.title, p.url = r.url,
    p.source_id = r.source_id, p.source_version = r.source_version
MERGE (m:BYDetector {id: r.detector})
MERGE (d:BYDataset {id: r.dataset})
MERGE (c:BYCondition {id: r.condition})
MERGE (e:BYExperiment {id: r.exp_id, detector: r.detector,
                       dataset: r.dataset, setting: r.condition})
SET e.map_pct = r.map_pct, e.unit_id = r.unit_id, e.page = r.page,
    e.table_no = r.table_no, e.table_row = r.table_row, e.table_col = r.table_col
MERGE (m)-[:HAS_RESULT]->(e)
MERGE (e)-[:ON_DATASET]->(d)
MERGE (e)-[:UNDER]->(c)
MERGE (e)-[:REPORTED_IN]->(p)
RETURN count(e) AS processed
"""

COMPARE = """
MATCH (:BYDetector {id: $left})-[:HAS_RESULT]->(a)-[:ON_DATASET]->(d:BYDataset)
MATCH (:BYDetector {id: $right})-[:HAS_RESULT]->(b)-[:ON_DATASET]->(d)
MATCH (a)-[:UNDER]->(c:BYCondition {id: $condition})<-[:UNDER]-(b)
MATCH (a)-[:REPORTED_IN]->(p:BYPaper)<-[:REPORTED_IN]-(b)
WHERE a.unit_id = b.unit_id AND a.table_no = b.table_no
  AND a.table_col = b.table_col
RETURN d.id AS dataset, c.id AS setting,
       a.table_row AS left_row, b.table_row AS right_row,
       a.map_pct AS left_map, b.map_pct AS right_map,
       round(a.map_pct - b.map_pct, 2) AS gap_pp,
       p.source_id AS source_id, p.source_version AS source_version,
       a.unit_id AS unit_id, a.page AS page, a.table_no AS table_no,
       a.table_col AS col, p.url AS url
ORDER BY table_no, left_row, right_row
"""


class KnowledgeGraph:
    def __init__(self):
        config = dotenv_values(KB / "neo4j.env", interpolate=False)
        user, _, password = (config.get("NEO4J_AUTH") or "").partition("/")
        if user != "neo4j" or not password:
            raise ValueError("请检查 data/knowledge/neo4j.env")

        self.driver = GraphDatabase.driver(
            "bolt://127.0.0.1:17687", auth=(user, password),
            connection_timeout=5,
        )

    def query(self, cypher, **params):
        result = self.driver.execute_query(
            cypher, parameters_=params, database_="neo4j",
        )
        return [record.data() for record in result.records]

    def build(self, rows):
        labels = ["BYPaper", "BYDetector", "BYDataset", "BYCondition", "BYExperiment"]
        for label in labels:
            self.query(
                f"CREATE CONSTRAINT {label}_id IF NOT EXISTS "
                f"FOR (n:{label}) REQUIRE n.id IS UNIQUE"
            )
        return self.query(IMPORT, rows=rows)[0]["processed"]

    def compare(self, left, right, condition="benchmark"):
        if left == right:
            raise ValueError("请指定两个不同的检测器")
        return self.query(COMPARE, left=left, right=right, condition=condition)

    def close(self):
        self.driver.close()
