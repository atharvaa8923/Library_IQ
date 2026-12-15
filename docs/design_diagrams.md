# Design diagrams (Mermaid)

## Source ERD
```mermaid
erDiagram
 BRANCHES ||--o{ MEMBERS : home
 BRANCHES ||--o{ COPIES : owns
 BRANCHES ||--o{ LOANS : checkout
 BRANCHES ||--o{ HOLDS : pickup
 AUTHORS ||--o{ TITLES : writes
 PUBLISHERS ||--o{ TITLES : publishes
 TITLES ||--o{ COPIES : has
 TITLES ||--o{ HOLDS : requested
 MEMBERS ||--o{ LOANS : borrows
 COPIES ||--o{ LOANS : loaned
 LOANS ||--o{ FINES : incurs
 MEMBERS ||--o{ FINES : owes
 MEMBERS ||--o{ HOLDS : requests
```
Audit log is a separate operational history table.

## Warehouse relationships
```mermaid
erDiagram
 DIM_BRANCH ||--o{ DIM_MEMBER : home
 DIM_DATE ||--o{ FACT_LOANS : checkout
 DIM_MEMBER ||--o{ FACT_LOANS : borrower
 DIM_TITLE ||--o{ FACT_LOANS : title
 DIM_BRANCH ||--o{ FACT_LOANS : branch
 FACT_LOANS ||--o{ FACT_FINES : loan
 DIM_DATE ||--o{ FACT_FINES : assessed
 DIM_MEMBER ||--o{ FACT_FINES : member
 DIM_BRANCH ||--o{ FACT_FINES : branch
 DIM_DATE ||--o{ FACT_HOLDS : requested
 DIM_TITLE ||--o{ FACT_HOLDS : title
 DIM_MEMBER ||--o{ FACT_HOLDS : member
 DIM_BRANCH ||--o{ FACT_HOLDS : branch
 DIM_DATE ||--o{ FACT_DIGITAL_ACTIVITY : date
 DIM_MEMBER ||--o{ FACT_DIGITAL_ACTIVITY : member
 DIM_TITLE ||--o{ FACT_DIGITAL_ACTIVITY : title
 DIM_DATE ||--o{ FACT_FEEDBACK : date
 DIM_MEMBER ||--o{ FACT_FEEDBACK : member
 DIM_BRANCH ||--o{ FACT_FEEDBACK : branch
 DIM_PROGRAM ||--o| FACT_PROGRAM_ATTENDANCE : event
 DIM_DATE ||--o{ FACT_PROGRAM_ATTENDANCE : date
 DIM_BRANCH ||--o{ FACT_PROGRAM_ATTENDANCE : branch
 DIM_MEMBER ||--o| ML_MEMBER_SCORES : scored
```
Conceptual cardinalities; nullable fact references and return date are defined in warehouse DDL.

## Data flow
```mermaid
flowchart LR
 M[MySQL] --> E[Python extract]
 N[MongoDB] --> E
 F[CSV and XLSX] --> E
 E --> S[PostgreSQL staging]
 E --> T[Validate and transform]
 T --> W[Warehouse delta load]
 T --> A[Audit and reconciliation]
 W --> D[Dashboard and ML]
 W --> Q[Validated NL2SQL]
 N --> R[Chunk and embed]
 R --> K[MongoDB chunk store]
 K --> L[Local Llama RAG]
 Q --> U[Streamlit]
 L --> U
 D --> U
 A --> U
```
