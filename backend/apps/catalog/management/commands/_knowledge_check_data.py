"""Knowledge-check quizzes: short, easy choice questions (1 mark each, marked automatically) that
check an intern has read the week's material.

Kept in step with the "Week 1 Knowledge Check: 10 MCQs" doc. Used by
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

CHECKS = {"week-1": ("Week 1 Knowledge Check", WEEK_1)}
