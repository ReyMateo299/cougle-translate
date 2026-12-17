# Final project requirements (CS 401R, Fall 2026)

Condensed from two sources: the course deck `Final_Project_F26.pptx`, and a "Final Project" slide photographed in class (slide 4). Where they differ, both versions are given; see [Where the sources differ](#where-the-sources-differ).
How our design meets each item: [architecture/README.md](architecture/README.md#requirement-coverage).

## Overview

- **Choice:** we pick the application, data sources, AWS services, approach and architecture.
- **Objective:** an end-to-end, cloud-based AI/ML system that integrates in-class concepts AND includes new services or capabilities not implemented in class or labs.
- **Measure:** would we be proud to put it on a resume and discuss it with employers?
- **Higher measure:** could it lead to a new company with high "impact for good"?
- **Team size:** 3 to 4 students.

## Group project milestones

| Milestone | Date |
|---|---|
| Form group | Nov 05, 2026 |
| Submit topic proposal (<1 page) | Nov 12, 2026 |
| Proposal approved (by Dr. T) | Nov 14, 2026 |
| Submit project charter | Nov 19, 2025 * |
| Model pipeline complete | Nov 24, 2025 * |
| **Code complete** | **Dec 10, 2025 *** |
| **Project presentations (~20 min)** | **Dec 16, 3-6 pm, 1230 TRNB** |
| **All class materials due** | **Dec 17, 2026, 11:59 pm** |

\* Printed as 2025 on the slide; read as 2026.

## System must have

- [x] End-to-end: data ingest through model monitoring
- [x] Pipeline services for data preparation, training, evaluation, deployment (or equivalent)
- [x] Model Registry
- [x] Feature Store or Vector Store ("Vector Database" on the class slide)
- [x] Model monitoring
- [x] API Gateway
- Multiple AWS accounts to separate dev, test and prod (class slide only). **Not required:** confirmed by Dr. T (Dec 15). We use one account
- [x] At least one "unique" service or approach that extends class experience
- [x] Demonstration in a simple application with a UI, used as part of the final presentation

## Must submit

To the group GitHub (deck). The class slide says code goes in as a link to a **public** GitHub repo, or a zip file.

- [x] Architecture diagram
- [x] Scaling projection: how the architecture would change for many users (document only)
- [x] Price estimates
- [x] Code, well structured and documented (public GitHub link or zip file)
- [x] Demo script showing results
- [x] Presentation
- [x] Video explaining the system to a CS student not in machine learning: 3-5 min (deck) or 2-5 min (class slide). **Aim for 3-5 min**, which meets both
- [x] Abstract (half page)

## Where the sources differ

| Topic | Deck | Class slide | What we do |
|---|---|---|---|
| Separate dev, test and prod AWS accounts | Not mentioned | Required | **Not required** (Dr. T confirmed Dec 15). We use one account |
| Video length | 3-5 min | 2-5 min | 3-5 min |
| Where code goes | Group GitHub | Public GitHub link or zip | Already met: the repo is public |

The class slide's title has an asterisk, which may mean it is subject to change. Its date is unknown, so we do not know which source is newer.

## Graded on

1. Meets minimum requirements
2. Extends in-class learning
3. Documentation
4. Complexity
5. Coolness factor

## Project charter contents

Project title; vision; member roles and responsibilities; values, commitments and communication; architecture and description; estimated cost (AWS Budget Calculator); project plan with Gantt chart and milestones.
