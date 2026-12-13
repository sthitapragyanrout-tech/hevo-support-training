"""The DBMS intern assessment: Sets A, B and C, 15 questions and 30 marks each.

Q1–Q8 are choice questions (1 mark each, marked automatically). Q9–Q11 are short answers (2 marks),
Q12–Q13 SQL queries (4 marks) and Q14–Q15 descriptive answers (4 marks), marked by the intern's
mentor against `key_points` (one mark per line).

Kept in step with the "DBMS Assessment: Sets A and B with Answer Key" and "DBMS Assessment: Set C
with Answer Key" docs. The quiz keeps line breaks in question text, so each SQL table definition
sits on its own line.
Used by `manage.py build_dbms_assessment`.
"""

from __future__ import annotations

from typing import Any


def choice(text: str, choices: list[str], answer: int, explanation: str) -> dict[str, Any]:
    return {"text": text, "choices": choices, "answer": answer, "explanation": explanation}


def written(text: str, marks: int, reference: str, points: list[str]) -> dict[str, Any]:
    return {
        "type": "written",
        "text": text,
        "max_marks": marks,
        "reference_answer": reference,
        "key_points": "\n".join(f"{p} (1 mark)" for p in points),
    }


EMPLOYEES = (
    "Tables:\n"
    "employees(emp_id, name, dept_id, salary, hire_date)\n"
    "departments(dept_id, dept_name)\n\n"
)
ORDERS = (
    "Tables:\n"
    "customers(customer_id, name, city)\n"
    "orders(order_id, customer_id, order_date, amount)\n\n"
)

SET_A: list[dict[str, Any]] = [
    choice(
        "A table Enrolment(student_id, course_id, student_name, course_fee) has the primary key "
        "(student_id, course_id). student_name depends only on student_id. Which normal form "
        "does this table violate first?",
        [
            "First normal form (1NF)",
            "Second normal form (2NF)",
            "Third normal form (3NF)",
            "Boyce-Codd normal form (BCNF), but not 2NF or 3NF",
        ],
        1,
        "student_name depends on only part of the composite key (student_id): a partial "
        "dependency, which breaks 2NF.",
    ),
    choice(
        "Which SQL command removes every row from a table but keeps the table's structure?",
        ["DROP TABLE", "TRUNCATE TABLE", "ALTER TABLE", "REMOVE TABLE"],
        1,
        "TRUNCATE empties the table and keeps its structure. DROP removes the table itself.",
    ),
    choice(
        "An ER diagram shows a many-to-many relationship between Student and Course. How is it "
        "usually implemented in a relational database?",
        [
            "Add a course_id column to the Student table.",
            "Add a student_id column to the Course table.",
            "Create a third (junction) table holding foreign keys to both Student and Course.",
            "Merge Student and Course into one table.",
        ],
        2,
        "A many-to-many relationship needs a junction table, for example "
        "Enrolment(student_id, course_id).",
    ),
    choice(
        "Which statement best describes OLAP compared with OLTP?",
        [
            "It handles many short insert and update transactions from day-to-day operations.",
            "It works on historical, summarized data and is used mainly for reading and analysis.",
            "It is based on the entity-relationship model.",
            "It typically accesses only tens of records per query.",
        ],
        1,
        "OLAP works on historical, summarized data and is read-heavy. OLTP handles current "
        "transactions, uses the ER model and reads tens of records at a time.",
    ),
    choice(
        "Bill Inmon defined a data warehouse as subject-oriented, integrated, time-variant "
        "and ______.",
        ["Volatile", "Real-time", "Non-volatile", "Normalized"],
        2,
        "Inmon's four properties: subject-oriented, integrated, time-variant, non-volatile.",
    ),
    choice(
        'An OLAP cube shows sales by city. Combining Chicago and New York into "USA", and '
        'Toronto and Vancouver into "Canada", is which OLAP operation?',
        ["Drill-down", "Roll-up", "Slice", "Pivot"],
        1,
        "Roll-up aggregates by climbing a concept hierarchy (city to country).",
    ),
    choice(
        "Which type of OLAP stores data in a relational database? It can handle larger amounts "
        "of data than the alternatives, but needs more processing time and disk space.",
        ["MOLAP", "ROLAP", "HOLAP", "OLTP"],
        1,
        "ROLAP stores data in a relational database: more data, but more processing time and "
        "disk space.",
    ),
    choice(
        "A data mart that takes its data directly from the source (OLTP) systems, with no "
        "central data warehouse in between, is called:",
        [
            "A dependent data mart",
            "An independent data mart",
            "A hybrid data mart",
            "A staging area",
        ],
        1,
        "An independent data mart is fed straight from the source systems.",
    ),
    written(
        "Explain the Atomicity and Durability properties of a transaction. Give one example of "
        "each using a bank transfer.",
        2,
        "Atomicity: the whole transaction happens or none of it does; if any step fails, "
        "everything is rolled back (the debit from A is undone if the credit to B fails). "
        "Durability: once committed, the changes survive crashes and power loss (a confirmed "
        "transfer is still there after a restart).",
        [
            "Atomicity (all or nothing) and Durability (committed changes survive failures), "
            "both explained correctly",
            "A correct bank-transfer example for each",
        ],
    ),
    written(
        "What is the difference between an INNER JOIN and a LEFT JOIN? Give a small example of "
        "when the results differ.",
        2,
        "INNER JOIN returns only rows that match in both tables. LEFT JOIN returns every row of "
        "the left table, with NULLs where the right table has no match. Example: a department "
        "with no employees appears in a LEFT JOIN from departments but not in an INNER JOIN.",
        [
            "INNER JOIN returns only matching rows; LEFT JOIN keeps every left row, with NULLs "
            "where there is no match",
            "A valid example of the results differing",
        ],
    ),
    written(
        "What is metadata in a data warehouse? Give two examples of what it records, and say why "
        "it matters when data is loaded regularly.",
        2,
        "Metadata is data about data. It records, for example, where data is stored or came "
        "from, its size, when it was created, the tables, attributes and data types, and which "
        "table is the source or target and how data is transformed. Because the source, target "
        "and transformation rules are defined once, regular (e.g. daily) loads run without "
        "setting them up again.",
        [
            'Metadata is "data about data", with any two correct examples of what it records',
            "Why it matters: rules defined once, so regular loads run without being set up again",
        ],
    ),
    written(
        f"{EMPLOYEES}Write a query that lists each department's name, number of employees and "
        "average salary. Include only departments with more than 3 employees, and sort by "
        "average salary, highest first.",
        4,
        "SELECT d.dept_name, COUNT(e.emp_id) AS employee_count, ROUND(AVG(e.salary), 2) AS "
        "avg_salary FROM departments d JOIN employees e ON e.dept_id = d.dept_id GROUP BY "
        "d.dept_id, d.dept_name HAVING COUNT(e.emp_id) > 3 ORDER BY avg_salary DESC;",
        [
            "Correct join on dept_id",
            "COUNT and AVG in the select list, with GROUP BY the department",
            "The filter is in HAVING, not WHERE",
            "ORDER BY average salary, descending",
        ],
    ),
    written(
        f"{EMPLOYEES}Write a query that lists the name, department name and salary of every "
        "employee who earns more than the average salary of their own department.",
        4,
        "SELECT e.name, d.dept_name, e.salary FROM employees e JOIN departments d ON d.dept_id = "
        "e.dept_id WHERE e.salary > (SELECT AVG(e2.salary) FROM employees e2 WHERE e2.dept_id = "
        "e.dept_id); Also accept a join to a grouped derived table, or AVG(salary) OVER "
        "(PARTITION BY dept_id) in a CTE.",
        [
            "Join to departments, with name, department name and salary in the select list",
            "A subquery that computes AVG(salary)",
            "The subquery is correlated on dept_id (the employee's own department)",
            "The comparison uses >",
        ],
    ),
    written(
        "Describe the architecture of a data warehouse, from the data sources to the end users. "
        "Cover the ETL process, the staging area, what the warehouse stores, data marts and how "
        "users query the data. Also explain why the warehouse is kept separate from the "
        "operational database.",
        4,
        "Sources (databases, flat files) feed ETL, which extracts, transforms (cleans, "
        "integrates) and loads the data through a staging area, temporary storage often inside "
        "the ETL tool. The warehouse holds raw data, metadata and aggregate data. Data marts "
        "split it by subject or department so each user group sees only its own data; users run "
        "OLAP queries or BI tools. It is kept separate so analysis doesn't affect live "
        "operational data, and because it holds integrated history designed for reading.",
        [
            "Sources feed ETL (extract, transform, load) through a temporary staging area",
            "The warehouse holds raw data, metadata and aggregate data",
            "Data marts per subject or department, restricted to user groups; users run OLAP "
            "queries or BI tools",
            "Two valid reasons for keeping it separate from the operational database",
        ],
    ),
    written(
        "Explain normalization up to third normal form (3NF). Describe what 1NF, 2NF and 3NF each "
        "require. Show, with your own example table, how a table that breaks 2NF or 3NF is split "
        "into smaller tables.",
        4,
        "Normalization reduces redundancy and avoids insert, update and delete anomalies. 1NF: "
        "atomic values, no repeating groups. 2NF: 1NF and no partial dependency on part of a "
        "composite key. 3NF: 2NF and no transitive dependency between non-key columns. Example: "
        "Enrolment(student_id, course_id, student_name, course_fee) splits into "
        "Student(student_id, student_name), Course(course_id, course_fee) and "
        "Enrolment(student_id, course_id).",
        [
            "Purpose (less redundancy, no anomalies) and 1NF: atomic values, no repeating groups",
            "2NF: no partial dependency on part of a composite key",
            "3NF: no transitive dependency between non-key columns",
            "A correct worked example of splitting a table",
        ],
    ),
]

SET_B: list[dict[str, Any]] = [
    choice(
        "In a table Orders(order_id, customer_id, order_date), customer_id refers to "
        "Customers(customer_id). Which statement is true?",
        [
            "customer_id in Orders is a foreign key and may repeat across rows.",
            "customer_id in Orders must be unique because it is a key.",
            "order_id is a foreign key because it identifies each order.",
            "A table can have only one candidate key.",
        ],
        0,
        "A foreign key may repeat because one customer can place many orders. order_id is the "
        "primary key, and a table can have several candidate keys.",
    ),
    choice(
        "Which constraint stops duplicate values in a column but, unlike a primary key, allows "
        "NULL?",
        ["PRIMARY KEY", "NOT NULL", "UNIQUE", "CHECK"],
        2,
        "UNIQUE stops duplicates but allows NULL; a primary key allows no NULLs. (SQL Server "
        "allows only one NULL in a UNIQUE column.)",
    ),
    choice(
        "An ER diagram shows a one-to-many relationship: one Department has many Employees. How "
        "is it usually implemented in a relational database?",
        [
            "Add a dept_id foreign key column to the Employee table.",
            "Add an emp_id column to the Department table.",
            "Create a third (junction) table for every relationship.",
            "Store a list of employee IDs in one Department column.",
        ],
        0,
        'In a one-to-many relationship, the foreign key goes on the "many" side.',
    ),
    choice(
        "In a star schema, what does the central fact table contain?",
        [
            "Descriptive attributes such as product names and customer addresses",
            "Dimension keys (foreign keys to the dimension tables) and measures such as units "
            "sold and revenue",
            "Only the primary keys of the source systems",
            "A copy of every dimension table, merged into one",
        ],
        1,
        "A fact table holds dimension keys and measures. Descriptive attributes live in the "
        "dimension tables.",
    ),
    choice(
        "In ETL, which step cleans and integrates the data, for example standardizing formats "
        "and removing inconsistencies?",
        ["Extract", "Transform", "Load", "Archive"],
        1,
        "Transform is the step where data is cleaned and integrated before loading.",
    ),
    choice(
        "An OLAP cube shows sales by quarter. Breaking Q1 into January, February and March is "
        "which OLAP operation?",
        ["Roll-up", "Drill-down", "Dice", "Pivot"],
        1,
        "Drill-down steps down a concept hierarchy (quarter to month).",
    ),
    choice(
        "Which schema has more than one fact table, with some dimension tables shared between "
        "them?",
        [
            "Star schema",
            "Snowflake schema",
            "Fact constellation (galaxy) schema",
            "Entity-relationship schema",
        ],
        2,
        "A fact constellation (galaxy) schema has several fact tables; the dimensions they share "
        "are called conformed dimensions.",
    ),
    choice(
        "Compared with a data warehouse, a data mart:",
        [
            "Stores enterprise-wide data from many subject areas.",
            "Covers a single subject or department, uses limited memory and takes less time to "
            "build.",
            "Must always be loaded directly from OLTP systems.",
            "Gives every user access to all of the company's data.",
        ],
        1,
        "A data mart is department-wide, has a single subject, uses limited memory and is quick "
        "to build.",
    ),
    written(
        "What is a database index? Name one benefit and one cost of adding an index to a column.",
        2,
        "An index is a separate data structure, usually a B-tree or B+ tree, that lets the "
        "database find rows without scanning the whole table. Benefit: faster WHERE, JOIN and "
        "ORDER BY on that column. Cost: extra storage, and slower INSERT, UPDATE and DELETE "
        "because the index must be updated too.",
        [
            "A correct definition of an index",
            "One valid benefit and one valid cost",
        ],
    ),
    written(
        "What is the difference between WHERE and HAVING? Give a small example of when you must "
        "use HAVING.",
        2,
        "WHERE filters rows before grouping and can't use aggregate functions. HAVING filters "
        'groups after GROUP BY and can use aggregates. Example: "departments with more than 3 '
        'employees" needs HAVING COUNT(*) > 3.',
        [
            "WHERE filters rows before grouping (no aggregates); HAVING filters groups after "
            "GROUP BY (with aggregates)",
            "A valid example that needs HAVING",
        ],
    ),
    written(
        "Explain the difference between the slice and dice OLAP operations, with an example of "
        "each.",
        2,
        "Slice picks one value of one dimension to give a sub-cube (e.g. only Q1 of the Time "
        "dimension). Dice picks values on two or more dimensions (e.g. Toronto and Vancouver, Q1 "
        "and Q2, mobile and modem).",
        [
            "Slice: one value of one dimension; dice: values on two or more dimensions",
            "A correct example of each",
        ],
    ),
    written(
        f"{ORDERS}Write a query that lists every customer's name and city with their total "
        "order amount for 2026. Customers with no orders in 2026 must still appear, with a total "
        "of 0. Sort by total, highest first.",
        4,
        "SELECT c.name, c.city, COALESCE(SUM(o.amount), 0) AS total_2026 FROM customers c LEFT "
        "JOIN orders o ON o.customer_id = c.customer_id AND o.order_date >= DATE '2026-01-01' "
        "AND o.order_date < DATE '2027-01-01' GROUP BY c.customer_id, c.name, c.city ORDER BY "
        "total_2026 DESC; Also accept YEAR(o.order_date) = 2026 in the ON clause, or a subquery "
        "with the same result.",
        [
            "LEFT JOIN from customers",
            "The 2026 date filter is in the ON clause, not WHERE",
            "SUM with COALESCE (or IFNULL) to show 0, with GROUP BY the customer",
            "ORDER BY total, descending",
        ],
    ),
    written(
        f"{ORDERS}Write a query that lists the order ID, customer name and amount of every order "
        "that is larger than that customer's own average order amount.",
        4,
        "SELECT o.order_id, c.name, o.amount FROM orders o JOIN customers c ON c.customer_id = "
        "o.customer_id WHERE o.amount > (SELECT AVG(o2.amount) FROM orders o2 WHERE "
        "o2.customer_id = o.customer_id); Also accept a join to a grouped derived table, or "
        "AVG(amount) OVER (PARTITION BY customer_id) in a CTE.",
        [
            "Join to customers, with order ID, customer name and amount in the select list",
            "A subquery that computes AVG(amount)",
            "The subquery is correlated on customer_id (that customer's own average)",
            "The comparison uses >",
        ],
    ),
    written(
        "Explain fact tables, dimension tables and measures. Then compare the star, snowflake and "
        "fact constellation (galaxy) schemas, with a small example of each.",
        4,
        "A fact table holds dimension keys and measures (values that can be summed or averaged, "
        "such as units sold and revenue); dimension tables hold descriptive attributes, each "
        "with a primary key. Star: each dimension is one table joined directly to the fact "
        "table. Snowflake: dimensions are normalized into sub-tables (dealer to location to "
        "country). Galaxy: two or more fact tables share dimension tables (Revenue and Product "
        "sharing Date and Branch), called conformed dimensions.",
        [
            "Fact table = dimension keys + measures; dimension tables = descriptive attributes",
            "Star schema: each dimension one table joined directly to the fact table",
            "Snowflake schema: dimension tables normalized into sub-tables",
            "Galaxy schema: several fact tables sharing conformed dimensions",
        ],
    ),
    written(
        "Explain insert, update and delete anomalies, with an example of each from one badly "
        "designed table. Show how splitting the table (normalization) removes them, and say when "
        "you might deliberately denormalize instead.",
        4,
        "Insert anomaly: a new course can't be added until a student enrols. Update anomaly: a "
        "changed fee must be edited in many rows, and missing one leaves the data inconsistent. "
        "Delete anomaly: deleting the last student on a course loses the course. Splitting into "
        "Student, Course and Enrolment stores each fact once. Denormalize for read-heavy "
        "reporting where fewer joins matter, such as a star schema in a data warehouse.",
        [
            "Insert and update anomalies, each with an example",
            "Delete anomaly, with an example",
            "The fix: split the table so each fact is stored once",
            "When to denormalize: read-heavy reporting, e.g. a star schema",
        ],
    ),
]

PRODUCTS = (
    "Tables:\n"
    "products(product_id, product_name, category, price)\n"
    "sales(sale_id, product_id, sale_date, quantity)\n\n"
)

SET_C: list[dict[str, Any]] = [
    choice(
        "A relation R(A, B, C, D) has the functional dependencies A → B, B → C and C → D. Which "
        "is the candidate key of R?",
        ["A", "B", "AB", "D"],
        0,
        "The closure of A is ABCD, so A determines every attribute, and nothing determines A. "
        "AB is a super key but not minimal.",
    ),
    choice(
        "Which SQL command gives another user permission to run SELECT on a table?",
        ["ALLOW", "GRANT", "REVOKE", "COMMIT"],
        1,
        "GRANT gives a privilege; REVOKE takes it back.",
    ),
    choice(
        "Which relational algebra operator picks the rows of a table that meet a condition, for "
        "example the employees with salary > 50000?",
        ["Projection (π)", "Selection (σ)", "Cartesian product (×)", "Union (∪)"],
        1,
        "Selection (σ) filters rows; projection (π) picks columns.",
    ),
    choice(
        "Which of these is an example of OLTP rather than OLAP?",
        [
            "An insurance company comparing the number of policies sold in each region over the "
            "last five years",
            "A bank deciding where a new ATM should go, based on past transaction patterns",
            "A supermarket server recording every product bought at the checkout",
            "A retailer studying which products sold best each festive season since 2020",
        ],
        2,
        "Recording each purchase is day-to-day transaction processing (OLTP). The other three "
        "analyse past data (OLAP).",
    ),
    choice(
        "Which type of OLAP combines MOLAP and ROLAP, and can drill through from the cube into "
        "the underlying relational data?",
        ["MOLAP", "ROLAP", "HOLAP", "OLTP"],
        2,
        "HOLAP (hybrid OLAP) uses the best of MOLAP and ROLAP and can drill through from the "
        "cube to the relational data.",
    ),
    choice(
        "A report shows Location down the side and Item across the top. Swapping them, so Item "
        "is down the side and Location across the top, is which OLAP operation?",
        ["Slice", "Dice", "Roll-up", "Pivot"],
        3,
        "Pivot rotates the axes to give another view of the same data.",
    ),
    choice(
        "In a schema, the Dealer dimension table is split into separate Location and Country "
        "tables, linked by foreign keys. Which schema is this?",
        [
            "Star schema",
            "Snowflake schema",
            "Fact constellation (galaxy) schema",
            "Flat file schema",
        ],
        1,
        "A snowflake schema normalises dimension tables into further tables (dealer to location "
        "to country).",
    ),
    choice(
        'A data warehouse is called "subject-oriented". What does this mean?',
        [
            "Data is organised and stored by business subject, such as sales or customers, "
            "rather than by the application that produced it.",
            "Data can be updated by each subject team at any time.",
            "Data is stored as snapshots, each for one period of time.",
            "Data is kept in one table per subject, with no links between them.",
        ],
        0,
        "Inmon: data is categorised and stored by business subject, not by application. "
        "Snapshots for each period describe time-variant.",
    ),
    written(
        "Explain the difference between a super key, a candidate key and a primary key. Give "
        "one example of each from a Student(roll_no, email, name) table.",
        2,
        "Super key: any set of columns that identifies each row uniquely. Candidate key: a "
        "minimal super key (no column can be removed). Primary key: the one candidate key chosen "
        "to identify rows, with no NULLs. Example: super key {roll_no, name}; candidate keys "
        "roll_no and email; primary key roll_no.",
        [
            "Super key, candidate key (minimal) and primary key (the chosen one) explained "
            "correctly",
            "A correct example of each",
        ],
    ),
    written(
        "In what order does the database process the clauses of a query (FROM, WHERE, GROUP BY, "
        "HAVING, SELECT, ORDER BY, LIMIT)? Use that order to explain why a column alias defined "
        "in SELECT can't be used in WHERE.",
        2,
        "FROM (with joins), WHERE, GROUP BY, HAVING, SELECT, ORDER BY, LIMIT. WHERE runs before "
        "SELECT, so the alias doesn't exist yet when WHERE is evaluated. (ORDER BY can use the "
        "alias because it runs after SELECT.)",
        [
            "The order: FROM, WHERE, GROUP BY, HAVING, SELECT, ORDER BY, LIMIT",
            "WHERE runs before SELECT, so the alias doesn't exist yet",
        ],
    ),
    written(
        "Give two advantages of running analysis on a data warehouse instead of directly on the "
        "operational databases.",
        2,
        "Any two: trends and strategic questions can be answered from historical data; data "
        "from many separate sources is integrated in one place, so one query can span teams or "
        "systems; queries are faster and results more accurate and stable, because the data is "
        "cleaned and doesn't change as live transactions come in; analysis doesn't slow down or "
        "risk the live systems.",
        [
            "One valid advantage",
            "A second, different valid advantage",
        ],
    ),
    written(
        f"{PRODUCTS}Write a query that lists, for each category, the total units sold and the "
        "total revenue (quantity × price) for sales made in 2026. Include only categories with "
        "revenue above 100000, and sort by revenue, highest first.",
        4,
        "SELECT p.category, SUM(s.quantity) AS units_sold, SUM(s.quantity * p.price) AS revenue "
        "FROM sales s JOIN products p ON p.product_id = s.product_id WHERE s.sale_date >= DATE "
        "'2026-01-01' AND s.sale_date < DATE '2027-01-01' GROUP BY p.category HAVING "
        "SUM(s.quantity * p.price) > 100000 ORDER BY revenue DESC; Also accept "
        "YEAR(s.sale_date) = 2026.",
        [
            "Correct join on product_id, and the 2026 filter in WHERE",
            "SUM of quantity and SUM of quantity × price, with GROUP BY category",
            "The revenue filter is in HAVING, not WHERE",
            "ORDER BY revenue, descending",
        ],
    ),
    written(
        f"{PRODUCTS}Write a query that lists the product name, category and price of the most "
        "expensive product in each category. If two products tie for the highest price, show "
        "both.",
        4,
        "SELECT p.product_name, p.category, p.price FROM products p WHERE p.price = (SELECT "
        "MAX(p2.price) FROM products p2 WHERE p2.category = p.category); Also accept a join to a "
        "grouped derived table (category, MAX(price)), or RANK() OVER (PARTITION BY category "
        "ORDER BY price DESC) = 1 in a CTE. Don't accept ROW_NUMBER(), which drops ties.",
        [
            "Name, category and price in the select list",
            "A subquery that computes MAX(price)",
            "The subquery is correlated on category (the highest price in that product's own "
            "category)",
            "Ties are kept: = (or >= ALL), not LIMIT 1",
        ],
    ),
    written(
        "Compare OLTP and OLAP on at least four points, such as purpose, kind of data, typical "
        "query and number of records accessed. Give one real example of each. Then explain how "
        "data gets from the OLTP systems into the data warehouse.",
        4,
        "OLTP runs the business, with current, highly detailed data; OLAP analyses the business, "
        "with historical, summarised data. OLTP is mostly writing and uses the ER model; OLAP is "
        "mostly reading and uses star, snowflake or galaxy schemas. OLTP reads tens of records "
        "per query, OLAP millions. Examples: a bank, supermarket or railway reservation server "
        "(OLTP); an insurance company comparing policies by region, or a bank choosing an ATM "
        "site (OLAP). ETL extracts data from the source systems, transforms it (integrates, "
        "standardises, removes inconsistencies) and loads it into the warehouse.",
        [
            "Purpose and data: running the business with current detail vs analysing it with "
            "historical, summarised data",
            "Workload and design: writing with the ER model vs reading with star, snowflake or "
            "galaxy schemas",
            "Records accessed (tens vs millions), and one correct example of each",
            "ETL: extract from the sources, transform (clean, integrate), load into the warehouse",
        ],
    ),
    written(
        "Explain the problems that can happen when transactions run at the same time: lost "
        "update, dirty read and unrepeatable read, with a short example of each. Then explain "
        "how lock-based concurrency control (shared and exclusive locks, and two-phase locking) "
        "prevents them, and name one problem locking can cause.",
        4,
        "Lost update: two transactions read the same balance and both write, so one update is "
        "lost. Dirty read: T2 reads a value T1 wrote, then T1 rolls back. Unrepeatable read: T1 "
        "reads a value twice and gets different results because T2 changed it in between. "
        "Shared locks let several transactions read; an exclusive lock is needed to write and "
        "blocks everyone else. Two-phase locking: a growing phase (only acquire locks), then a "
        "shrinking phase (only release), which makes schedules serialisable; strict 2PL holds "
        "exclusive locks until commit, which prevents dirty reads. Locking can cause deadlock "
        "(or starvation): two transactions each waiting for the other's lock.",
        [
            "Lost update and dirty read, each with an example",
            "Unrepeatable read, with an example",
            "Shared and exclusive locks, and two-phase locking (growing then shrinking phase)",
            "One problem locking causes: deadlock or starvation, with an example",
        ],
    ),
]

SETS = {"A": SET_A, "B": SET_B, "C": SET_C}
