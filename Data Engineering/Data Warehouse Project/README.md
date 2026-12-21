# PostgreSQL Data Warehouse

An end-to-end SQL data warehousing project that integrates customer, product, and sales data from two source systems (CRM and ERP). The project uses PostgreSQL and a three-layer Medallion Architecture to transform raw CSV files into a business-ready star schema.

This is a guided project adapted from [Data with Baraa's SQL Data Warehouse Project](https://github.com/DataWithBaraa/sql-data-warehouse-project), which originally uses Microsoft SQL Server. The implementation has been adapted to PostgreSQL, including data ingestion, PL/pgSQL procedures, transformations, and data quality checks.

## Project objectives

- Integrate data from multiple source systems into a relational data warehouse.
- Build a repeatable, full-load ETL process using SQL.
- Clean, standardize, and validate source data while preserving the raw data layer.
- Design a dimensional model that supports sales and customer analytics.
- Detect and document data quality issues at each stage of the pipeline.

## Data architecture

The warehouse is organized into three schemas: `bronze`, `silver`, and `gold`.

```mermaid
flowchart LR
    CRM["CRM CSV files"] --> B["Bronze<br/>Raw tables"]
    ERP["ERP CSV files"] --> B
    B -->|Clean and transform| S["Silver<br/>Cleaned tables"]
    S -->|Join and model| G["Gold<br/>Dimensional views"]
    G --> A["SQL analytics<br/>and reporting"]
```

| Layer | Responsibility | Storage |
| --- | --- | --- |
| Bronze | Import source records without business transformations; profile raw data quality. | Tables |
| Silver | Deduplicate, normalize, validate, and enrich data for downstream use. | Tables |
| Gold | Combine the cleaned data into an analytics-ready dimensional model. | SQL views |

### Bronze: data ingestion

The Bronze layer loads six CSV files using PostgreSQL's server-side `COPY` command. The stored procedure `bronze.load_bronze()` truncates and reloads the source tables for a full refresh.

| Source | CSV file | Bronze table |
| --- | --- | --- |
| CRM | `cust_info.csv` | `bronze.crm_cust_info` |
| CRM | `prd_info.csv` | `bronze.crm_prd_info` |
| CRM | `sales_details.csv` | `bronze.crm_sales_details` |
| ERP | `CUST_AZ12.csv` | `bronze.erp_cust_az12` |
| ERP | `LOC_A101.csv` | `bronze.erp_loc_a101` |
| ERP | `PX_CAT_G1V2.csv` | `bronze.erp_px_cat_g1v2` |

The raw records are retained in their source-oriented structure, subject to CSV parsing and the Bronze column definitions. Source quality warnings are investigated rather than corrected in place.

### Silver: data cleaning and transformation

The Silver layer uses `silver.load_silver()` to refresh the six transformed tables from Bronze.

Key transformations include:

- **Customers:** remove records with missing customer IDs, deduplicate customers by ID, and normalize names, gender, and marital status.
- **Products:** extract category and product keys, standardize product lines, handle missing costs, and derive product validity intervals using window functions.
- **Sales:** convert source date values into PostgreSQL dates, handle invalid dates as `NULL`, and reconcile sales amounts, quantities, and unit prices where sufficient valid information exists.
- **ERP data:** standardize customer identifiers, gender and country values; replace future birthdates with `NULL`; trim category attributes.

The procedure reports row counts and execution durations through `RAISE NOTICE`. Errors are propagated to the caller, so an unsuccessful Silver load is not reported as a successful refresh.

### Gold: dimensional modeling

The Gold layer presents two dimensions and one fact view.

```mermaid
erDiagram
    DIM_CUSTOMERS ||--o{ FACT_SALES : customer_key
    DIM_PRODUCTS ||--o{ FACT_SALES : product_key

    DIM_CUSTOMERS {
        bigint customer_key PK
        int customer_id
        varchar customer_number
        varchar first_name
        varchar last_name
        varchar country
        varchar marital_status
        varchar gender
        date birthdate
        date create_date
    }

    DIM_PRODUCTS {
        bigint product_key PK
        int product_id
        varchar product_number
        varchar product_name
        varchar category_id
        varchar category
        varchar subcategory
        varchar maintenance
        numeric cost
        varchar product_line
        date start_date
    }

    FACT_SALES {
        varchar order_number
        bigint customer_key FK
        bigint product_key FK
        date order_date
        date shipping_date
        date due_date
        numeric sales_amount
        int quantity
        numeric price
    }
```

| View | Grain and purpose |
| --- | --- |
| `gold.dim_customers` | One intended row per customer, enriched with ERP demographic and location data. |
| `gold.dim_products` | One intended current row per product number, enriched with ERP category attributes. Historical product versions are excluded. |
| `gold.fact_sales` | One intended row per Silver sales detail (order line), with dimension keys and sales measures. Multiple lines may share an order number. |

The keys in the diagram represent logical relationships between views, not database-enforced primary or foreign key constraints. Quality checks verify uniqueness and matching references.

## Data quality and testing

Quality checks are SQL-based and read-only. They are run after each respective layer.

| Layer | Main checks |
| --- | --- |
| Bronze | Populated tables, missing identifiers, duplicate keys, whitespace, missing values, invalid costs or sales values, and date anomalies. |
| Silver | Expected row counts, uniqueness, standardized values, product validity intervals, sales calculation consistency, missing or inconsistent dates, and source-to-dimension references. |
| Gold | Unique dimension keys, valid fact-to-dimension references, valid measures and dates, and reconciliation of row counts, total sales, and quantity against Silver. |

The Bronze and Silver summary queries distinguish:

- **PASSED:** no violations found.
- **WARNING:** a source anomaly or a tolerated missing value that requires review.
- **FAILED:** an empty required table or a violation of an enforced quality expectation.

The Gold test script uses PASS/FAIL and includes diagnostic queries. Missing order dates remain visible instead of being replaced with invented dates.

Quality checks are not a guarantee of correctness: for example, tests over empty tables are not informative, and key checks must be interpreted alongside row counts. Re-run the tests after each full refresh and investigate failures before relying on the analytical results.

## Repository structure

Suggested organization of the project files:

```text
data-warehouse-project/
├── datasets/
│   ├── source_crm/
│   │   ├── cust_info.csv
│   │   ├── prd_info.csv
│   │   └── sales_details.csv
│   └── source_erp/
│       ├── CUST_AZ12.csv
│       ├── LOC_A101.csv
│       └── PX_CAT_G1V2.csv
├── scripts/
│   ├── bronze/
│   │   ├── ddl_bronze.sql
│   │   └── proc_load_bronze.sql
│   ├── silver/
│   │   ├── ddl_silver.sql
│   │   └── proc_load_silver.sql
│   └── gold/
│       └── ddl_gold.sql
├── tests/
│   ├── quality_checks_bronze.sql
│   ├── quality_checks_silver.sql
│   └── quality_checks_gold.sql
└── README.md
```

## Getting started

### 1. Prerequisites

- A running PostgreSQL instance with stored procedure support.
- pgAdmin 4 or the `psql` command-line client.
- The original CRM and ERP CSV datasets from the [upstream project](https://github.com/DataWithBaraa/sql-data-warehouse-project).
- Database permissions to create schemas, tables, views, functions, and procedures; truncate and insert into warehouse tables; and read the server-side CSV files.

Create a dedicated database, for example `data_warehouse`. Connect to that database before running the scripts. Check that the Bronze column types match the transformation logic, especially whether sales dates are raw `YYYYMMDD` values or already typed as `DATE`.

### 2. Configure source paths

Update every `COPY ... FROM` path in the Bronze procedure to match the location of the datasets on the PostgreSQL server.

For example, on a local Windows installation:

```sql
COPY bronze.crm_cust_info
FROM 'C:/path/to/datasets/source_crm/cust_info.csv'
WITH (FORMAT CSV, HEADER TRUE, DELIMITER ',');
```

The file must be accessible to the PostgreSQL server process. A remote PostgreSQL server cannot read a path solely on the pgAdmin client machine. Alternatively, a client-side import workflow can be used, but it would need to be adapted to the procedure-based pipeline.

### 3. Run the warehouse pipeline

Execute the SQL scripts in the following order, using the same database:

| Step | Script or command | Purpose |
| ---: | --- | --- |
| 1 | `ddl_bronze.sql` | Create the Bronze schema and tables. |
| 2 | `proc_load_bronze.sql` | Define the Bronze loading procedure. |
| 3 | `CALL bronze.load_bronze();` | Load all six source files. |
| 4 | `quality_checks_bronze.sql` | Check source coverage and raw data quality. |
| 5 | `ddl_silver.sql` | Create the Silver schema and tables. |
| 6 | `proc_load_silver.sql` | Define the transformation procedure and date helper. |
| 7 | `CALL silver.load_silver();` | Transform and load the cleaned records. |
| 8 | `quality_checks_silver.sql` | Validate the transformations. |
| 9 | `ddl_gold.sql` | Define the Gold dimensions and sales fact view. |
| 10 | `quality_checks_gold.sql` | Validate the dimensional model and reconciliation. |

To view procedure logs in pgAdmin, open the **Messages** tab after running the relevant `CALL` statement. If necessary, enable notice messages for the session:

```sql
SET client_min_messages TO NOTICE;
```

Once the Gold views are created, they reflect the current Silver data automatically. There is no separate Gold loading procedure.

**Refresh behavior:** Bronze and Silver loads use `TRUNCATE` before reloading data. Run them only against the intended dedicated warehouse tables. A full refresh replaces existing table contents.

## Example analytical queries

### Revenue by product category

```sql
SELECT
    COALESCE(p.category, 'Unknown') AS category,
    ROUND(SUM(f.sales_amount), 2) AS revenue
FROM gold.fact_sales AS f
LEFT JOIN gold.dim_products AS p
    ON f.product_key = p.product_key
GROUP BY COALESCE(p.category, 'Unknown')
ORDER BY revenue DESC NULLS LAST;
```

### Monthly sales performance

```sql
SELECT
    DATE_TRUNC('month', order_date)::DATE AS sales_month,
    COUNT(DISTINCT order_number) AS orders,
    SUM(quantity) AS units_sold,
    ROUND(SUM(sales_amount), 2) AS revenue
FROM gold.fact_sales
WHERE order_date IS NOT NULL
GROUP BY DATE_TRUNC('month', order_date)
ORDER BY sales_month;
```

Sales with unknown order dates are excluded from this time-based analysis, but remain in the underlying fact view.

## Acknowledgements

The original datasets, project concept, and SQL Server-based tutorial are credited to **Baraa Khatib Salkini (Data with Baraa)**:

- [Original SQL Data Warehouse Project](https://github.com/DataWithBaraa/sql-data-warehouse-project)
- [Data with Baraa SQL resources](https://www.datawithbaraa.com/wiki/sql)

The focus of this project is adapting the implementation to PostgreSQL, understanding the underlying data engineering concepts, and strengthening the data validation and transformation workflow. Refer to the upstream repository for its original license and dataset terms.
