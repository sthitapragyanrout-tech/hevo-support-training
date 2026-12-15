"""Knowledge-check quizzes: short, easy choice questions (1 mark each, marked automatically) that
check an intern has read the week's material.

Kept in step with the "Week 1 Knowledge Check: 10 MCQs" and "Week 2 Knowledge Check: 10 MCQs"
docs. Used by
`manage.py add_knowledge_check`.
"""

from __future__ import annotations

from typing import Any

from ._dbms_assessment_data import choice

WEEK_1: list[dict[str, Any]] = [
    # Scaler DBMS course, Module 1
    choice(
        "What is a problem with keeping data in plain files instead of a DBMS?",
        [
            "Files can't store text.",
            "The same data gets copied into many files and can go out of sync.",
            "Programs can't open files.",
            "Files are always slower to read than any database.",
        ],
        1,
        "Files lead to redundant copies that become inconsistent; a DBMS stores each fact once. "
        "(Scaler, Module 1: Why not simply use files: Files vs DBMS)",
    ),
    choice(
        "A primary key column can contain:",
        [
            "Duplicate values, but no NULLs",
            "NULLs, but no duplicate values",
            "Neither duplicate values nor NULLs",
            "Both duplicate values and NULLs",
        ],
        2,
        "A primary key must be unique and can't be NULL. (Scaler, Module 1: Tables and Keys)",
    ),
    choice(
        "Every customer_id in an Orders table must match a customer_id that exists in the "
        "Customers table. Which constraint enforces this?",
        ["Foreign key (referential integrity)", "UNIQUE", "CHECK", "NOT NULL"],
        0,
        "A foreign key makes each value match an existing primary key in the other table. "
        "(Scaler, Module 1: Integrity Constraints)",
    ),
    # StationX Unix commands cheat sheet
    choice(
        "Which command shows the full path of the directory you're currently in?",
        ["cd", "ls", "whoami", "pwd"],
        3,
        "pwd displays the path of the current working directory. (Unix cheat sheet: File "
        "Management)",
    ),
    choice(
        "What does cmd >> file do?",
        [
            "Replaces the contents of file with the output of cmd",
            "Adds the output of cmd to the end of file",
            "Reads the input for cmd from file",
            "Throws away the output of cmd",
        ],
        1,
        ">> appends; > overwrites; < reads input from a file. (Unix cheat sheet: Input/Output "
        "Redirection)",
    ),
    choice(
        "After chmod 754 report.sh, what can the file's owner do with it?",
        ["Read only", "Read and execute", "Read, write and execute", "Write and execute"],
        2,
        "The first digit is the owner: 7 = 4 + 2 + 1 = read, write and execute. (Unix cheat "
        "sheet: File Permissions, Numeric Representation)",
    ),
    # Client-Server Architecture doc, Day 01
    choice(
        "In a three-tier architecture, which tier holds the database server?",
        ["Presentation tier", "Application tier", "Data tier", "Client tier"],
        2,
        "Presentation tier = user interface, application tier = processing, data tier = "
        "database server. (Client-server doc: Categories of Client-Server Computing)",
    ),
    choice(
        "HTTP is a stateless protocol. What does that mean?",
        [
            "Each request is independent of earlier ones, so cookies or sessions are needed to "
            "remember the user.",
            "The server remembers every request a client has made, so no cookies are needed.",
            "The connection between client and server stays open all day.",
            "Only one client can connect to the server at a time.",
        ],
        0,
        "Each HTTP request is independent, so cookies or sessions keep state between requests. "
        "(Client-server doc: Stateless protocol)",
    ),
    choice(
        "Which load balancing algorithm sends each new request to the server with the fewest "
        "active connections?",
        ["Round robin", "Weighted round robin", "Least response time", "Least connections"],
        3,
        "Least connections routes traffic to the server with the fewest active connections. "
        "(Client-server doc: Load Balancing Algorithms)",
    ),
    choice(
        "An intern signs in to the LMS successfully, but is blocked from opening the admin "
        "console. Which process blocked them?",
        ["Authentication", "Authorization", "Single sign-on (SSO)", "Caching"],
        1,
        "Authentication checked who they are (sign-in worked); authorization decides what they "
        "may access. (Client-server doc: Authentication and Authorization)",
    ),
]

WEEK_2: list[dict[str, Any]] = [
    choice(
        "In a data warehouse, where is data held for a short time after it is extracted from "
        "the sources and before it is loaded into the warehouse?",
        ["In a data mart", "In the staging area", "In an OLAP cube", "In the fact table"],
        1,
        "The staging area (staging database) is temporary storage between extraction and "
        "loading. (Data warehousing video 2, 7:42; also video 1, 50:34)",
    ),
    choice(
        "Compared with the operational systems, what kind of data does a data warehouse hold?",
        [
            "Historical data, not real-time data",
            "Only today's live transactions",
            "Only data typed in by hand",
            "Only images and documents",
        ],
        0,
        "Operational systems hold current, real-time data; the warehouse holds historical data "
        "for analysis. (Data warehousing video 1, 16:30)",
    ),
    choice(
        "Which of these is a popular ETL tool named in the data warehousing webinar?",
        ["Microsoft Word", "Snowsight", "Informatica", "Photoshop"],
        2,
        "Informatica and Talend were named as the most popular tools for extraction, "
        "transformation and loading. (Data warehousing video 1, 37:55)",
    ),
    choice(
        'Which Snowflake layer is called the "brain" of Snowflake, handling sign-in, access '
        "and metadata?",
        [
            "Storage layer",
            "Compute layer (virtual warehouses)",
            "Micro-partition layer",
            "Cloud services layer",
        ],
        3,
        "The cloud services layer is the brain: authentication and authorization, metadata, "
        "query optimisation. (Video 02: Snowflake architecture, 8:50)",
    ),
    choice(
        "What is Snowsight?",
        [
            "Snowflake's modern web interface, which replaces the legacy web UI",
            "A command-line tool for loading files",
            "A type of virtual warehouse",
            "Snowflake's backup storage",
        ],
        0,
        "Snowsight is the modern web UI (worksheets, dashboards, data and compute menus) that "
        "replaces the legacy web UI. (Video 03: Snowsight, 1:10)",
    ),
    choice(
        "Which of these describes Snowflake micro-partitions?",
        [
            "Files you can open and edit by hand",
            "Immutable files of 50 to 500 MB (before compression), stored by column",
            "One large file per table, rewritten on every insert",
            "Row-based files of at most 1 MB",
        ],
        1,
        "Micro-partitions are 50-500 MB uncompressed, immutable, encrypted, compressed and "
        "columnar; new data creates new micro-partitions. (Video 05: Micro-partitions, 7:24)",
    ),
    choice(
        "What is the default time travel period on Snowflake's Standard edition?",
        ["0 days", "1 day", "7 days", "90 days"],
        1,
        "The default is 1 day on Standard (0 or 1 allowed); higher editions allow up to 90 days. "
        "After it ends, data goes to fail-safe. (Video 06: Time travel, 5:12)",
    ),
    choice(
        "Which table constraint does Snowflake actually enforce?",
        ["PRIMARY KEY", "FOREIGN KEY", "UNIQUE", "NOT NULL"],
        3,
        "Snowflake enforces only NOT NULL; the others are kept as placeholders, for example to "
        "ease migration. (Video 07: Information schema, 14:52)",
    ),
    choice(
        "What must a SQL Server table have before change tracking can track its changes?",
        ["An index on every column", "A trigger", "A primary key", "A timestamp column"],
        2,
        "Tables must have primary keys for change tracking to work. (Video 08: SQL Server change "
        "tracking, 7:03)",
    ),
    choice(
        "Which MySQL command removes old binary log files?",
        ["DELETE BINARY LOGS", "DROP BINLOG", "TRUNCATE LOGS", "PURGE BINARY LOGS"],
        3,
        "PURGE BINARY LOGS TO '<file>' (or BEFORE '<date>') removes the older binlog files. "
        "(Video 09: MySQL binary logs, 13:09)",
    ),
]

CHECKS = {
    "week-1": ("Week 1 Knowledge Check", WEEK_1),
    "week-2": ("Week 2 Knowledge Check", WEEK_2),
}
