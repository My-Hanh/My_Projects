/*
===============================================================================
Stored Procedure: Load Silver Layer (Bronze -> Silver) - PostgreSQL
===============================================================================
Purpose:
    Full-load the six Silver tables from the Bronze tables.
    Clean, normalize and transform source data.
    Log row counts and durations through RAISE NOTICE.

Prerequisites:
    Run ddl_silver.sql and load the Bronze Layer first.
    Bronze column names must match the supplied SQL Server procedure.

Usage:
    CALL silver.load_silver();

Transaction:
    No internal COMMIT. All six table loads are atomic when called normally.
    Any error is re-raised so the caller can roll back the transaction.
===============================================================================
*/

-- Convert YYYYMMDD values to DATE without failing on invalid calendar dates.
CREATE OR REPLACE FUNCTION silver.parse_yyyymmdd(raw_date TEXT)
RETURNS DATE
LANGUAGE plpgsql
IMMUTABLE
STRICT
AS $$
DECLARE
    v_date TEXT := BTRIM(raw_date);
BEGIN
    IF v_date !~ '^[0-9]{8}$' OR v_date = '00000000' THEN
        RETURN NULL;
    END IF;

    RETURN MAKE_DATE(
        SUBSTRING(v_date FROM 1 FOR 4)::INT,
        SUBSTRING(v_date FROM 5 FOR 2)::INT,
        SUBSTRING(v_date FROM 7 FOR 2)::INT
    );
EXCEPTION
    WHEN datetime_field_overflow THEN
        RETURN NULL;
END;
$$;


CREATE OR REPLACE PROCEDURE silver.load_silver()
LANGUAGE plpgsql
AS $$
DECLARE
    v_batch_start_time TIMESTAMPTZ := CLOCK_TIMESTAMP();
    v_start_time       TIMESTAMPTZ;
    v_row_count        BIGINT;
BEGIN
    RAISE NOTICE '================================================';
    RAISE NOTICE 'Loading Silver Layer';
    RAISE NOTICE '================================================';

    RAISE NOTICE '------------------------------------------------';
    RAISE NOTICE 'Loading CRM Tables';
    RAISE NOTICE '------------------------------------------------';

    -- 1. CRM Customer Information
    v_start_time := CLOCK_TIMESTAMP();

    RAISE NOTICE '>> Truncating Table: silver.crm_cust_info';
    TRUNCATE TABLE silver.crm_cust_info;

    RAISE NOTICE '>> Inserting Data Into: silver.crm_cust_info';
    INSERT INTO silver.crm_cust_info (
        cst_id,
        cst_key,
        cst_firstname,
        cst_lastname,
        cst_marital_status,
        cst_gndr,
        cst_create_date
    )
    SELECT
        cst_id,
        TRIM(cst_key),
        TRIM(cst_firstname),
        TRIM(cst_lastname),
        CASE UPPER(TRIM(cst_marital_status))
            WHEN 'S' THEN 'Single'
            WHEN 'M' THEN 'Married'
            ELSE 'n/a'
        END,
        CASE UPPER(TRIM(cst_gndr))
            WHEN 'F' THEN 'Female'
            WHEN 'M' THEN 'Male'
            ELSE 'n/a'
        END,
        cst_create_date
    FROM (
        SELECT
            *,
            ROW_NUMBER() OVER (
                PARTITION BY cst_id
                ORDER BY cst_create_date DESC NULLS LAST,
                         cst_key, cst_firstname, cst_lastname,
                         cst_marital_status, cst_gndr
            ) AS flag_last
        FROM bronze.crm_cust_info
        WHERE cst_id IS NOT NULL
    ) AS t
    WHERE flag_last = 1;

    GET DIAGNOSTICS v_row_count = ROW_COUNT;
    RAISE NOTICE '>> Rows Loaded: %', v_row_count;
    RAISE NOTICE '>> Load Duration: % seconds',
        ROUND(EXTRACT(EPOCH FROM CLOCK_TIMESTAMP() - v_start_time)::NUMERIC, 3);
    RAISE NOTICE '>> -------------';


    -- 2. CRM Product Information
    v_start_time := CLOCK_TIMESTAMP();

    RAISE NOTICE '>> Truncating Table: silver.crm_prd_info';
    TRUNCATE TABLE silver.crm_prd_info;

    RAISE NOTICE '>> Inserting Data Into: silver.crm_prd_info';
    INSERT INTO silver.crm_prd_info (
        prd_id,
        cat_id,
        prd_key,
        prd_nm,
        prd_cost,
        prd_line,
        prd_start_dt,
        prd_end_dt
    )
    SELECT
        prd_id,
        REPLACE(SUBSTRING(prd_key FROM 1 FOR 5), '-', '_'),
        SUBSTRING(prd_key FROM 7),
        TRIM(prd_nm),
        COALESCE(prd_cost, 0),
        CASE UPPER(TRIM(prd_line))
            WHEN 'M' THEN 'Mountain'
            WHEN 'R' THEN 'Road'
            WHEN 'S' THEN 'Other Sales'
            WHEN 'T' THEN 'Touring'
            ELSE 'n/a'
        END,
        prd_start_dt::DATE,
        LEAD(prd_start_dt::DATE) OVER (
            PARTITION BY prd_key
            ORDER BY prd_start_dt NULLS LAST, prd_id
        ) - 1
    FROM bronze.crm_prd_info;

    GET DIAGNOSTICS v_row_count = ROW_COUNT;
    RAISE NOTICE '>> Rows Loaded: %', v_row_count;
    RAISE NOTICE '>> Load Duration: % seconds',
        ROUND(EXTRACT(EPOCH FROM CLOCK_TIMESTAMP() - v_start_time)::NUMERIC, 3);
    RAISE NOTICE '>> -------------';


    -- 3. CRM Sales Details
    v_start_time := CLOCK_TIMESTAMP();

    RAISE NOTICE '>> Truncating Table: silver.crm_sales_details';
    TRUNCATE TABLE silver.crm_sales_details;

    RAISE NOTICE '>> Inserting Data Into: silver.crm_sales_details';

    -- Prefer a positive source unit price. If unavailable, derive price from
    -- a positive source sales amount and quantity. If that is impossible,
    -- use the magnitude of a negative source price as a final fallback.
    -- Do not manufacture a value when quantity and price are insufficient.
    WITH cleaned_sales AS (
        SELECT
            sls_ord_num,
            sls_prd_key,
            sls_cust_id,
            sls_order_dt,
            sls_ship_dt,
            sls_due_dt,
            sls_sales,
            sls_quantity,
            CASE
                WHEN sls_price > 0 THEN sls_price::NUMERIC
                WHEN sls_sales > 0 AND sls_quantity > 0
                    THEN sls_sales::NUMERIC / NULLIF(sls_quantity, 0)
                WHEN sls_price < 0 THEN ABS(sls_price::NUMERIC)
                ELSE NULL
            END AS corrected_price
        FROM bronze.crm_sales_details
    )
    INSERT INTO silver.crm_sales_details (
        sls_ord_num,
        sls_prd_key,
        sls_cust_id,
        sls_order_dt,
        sls_ship_dt,
        sls_due_dt,
        sls_sales,
        sls_quantity,
        sls_price
    )
    SELECT
        TRIM(sls_ord_num),
        TRIM(sls_prd_key),
        sls_cust_id,
        silver.parse_yyyymmdd(sls_order_dt::TEXT),
        silver.parse_yyyymmdd(sls_ship_dt::TEXT),
        silver.parse_yyyymmdd(sls_due_dt::TEXT),
        CASE
            WHEN sls_quantity > 0 AND corrected_price IS NOT NULL THEN
                CASE
                    WHEN sls_sales > 0
                         AND ABS(sls_sales::NUMERIC -
                                 sls_quantity * corrected_price) < 0.000001
                        THEN sls_sales::NUMERIC
                    ELSE sls_quantity * corrected_price
                END
            ELSE NULL
        END,
        sls_quantity,
        corrected_price
    FROM cleaned_sales;

    GET DIAGNOSTICS v_row_count = ROW_COUNT;
    RAISE NOTICE '>> Rows Loaded: %', v_row_count;
    RAISE NOTICE '>> Load Duration: % seconds',
        ROUND(EXTRACT(EPOCH FROM CLOCK_TIMESTAMP() - v_start_time)::NUMERIC, 3);
    RAISE NOTICE '>> -------------';


    RAISE NOTICE '------------------------------------------------';
    RAISE NOTICE 'Loading ERP Tables';
    RAISE NOTICE '------------------------------------------------';

    -- 4. ERP Customer Information
    v_start_time := CLOCK_TIMESTAMP();

    RAISE NOTICE '>> Truncating Table: silver.erp_cust_az12';
    TRUNCATE TABLE silver.erp_cust_az12;

    RAISE NOTICE '>> Inserting Data Into: silver.erp_cust_az12';
    INSERT INTO silver.erp_cust_az12 (
        cid,
        bdate,
        gen
    )
    SELECT
        CASE
            WHEN TRIM(cid) LIKE 'NAS%' THEN SUBSTRING(TRIM(cid) FROM 4)
            ELSE TRIM(cid)
        END,
        CASE
            WHEN bdate::DATE > CURRENT_DATE THEN NULL
            ELSE bdate::DATE
        END,
        CASE
            WHEN UPPER(TRIM(gen)) IN ('F', 'FEMALE') THEN 'Female'
            WHEN UPPER(TRIM(gen)) IN ('M', 'MALE') THEN 'Male'
            ELSE 'n/a'
        END
    FROM bronze.erp_cust_az12;

    GET DIAGNOSTICS v_row_count = ROW_COUNT;
    RAISE NOTICE '>> Rows Loaded: %', v_row_count;
    RAISE NOTICE '>> Load Duration: % seconds',
        ROUND(EXTRACT(EPOCH FROM CLOCK_TIMESTAMP() - v_start_time)::NUMERIC, 3);
    RAISE NOTICE '>> -------------';


    -- 5. ERP Customer Location
    v_start_time := CLOCK_TIMESTAMP();

    RAISE NOTICE '>> Truncating Table: silver.erp_loc_a101';
    TRUNCATE TABLE silver.erp_loc_a101;

    RAISE NOTICE '>> Inserting Data Into: silver.erp_loc_a101';
    INSERT INTO silver.erp_loc_a101 (
        cid,
        cntry
    )
    SELECT
        REPLACE(TRIM(cid), '-', ''),
        CASE
            WHEN UPPER(TRIM(cntry)) = 'DE' THEN 'Germany'
            WHEN UPPER(TRIM(cntry)) IN ('US', 'USA') THEN 'United States'
            WHEN TRIM(cntry) = '' OR cntry IS NULL THEN 'n/a'
            ELSE TRIM(cntry)
        END
    FROM bronze.erp_loc_a101;

    GET DIAGNOSTICS v_row_count = ROW_COUNT;
    RAISE NOTICE '>> Rows Loaded: %', v_row_count;
    RAISE NOTICE '>> Load Duration: % seconds',
        ROUND(EXTRACT(EPOCH FROM CLOCK_TIMESTAMP() - v_start_time)::NUMERIC, 3);
    RAISE NOTICE '>> -------------';


    -- 6. ERP Product Categories
    v_start_time := CLOCK_TIMESTAMP();

    RAISE NOTICE '>> Truncating Table: silver.erp_px_cat_g1v2';
    TRUNCATE TABLE silver.erp_px_cat_g1v2;

    RAISE NOTICE '>> Inserting Data Into: silver.erp_px_cat_g1v2';
    INSERT INTO silver.erp_px_cat_g1v2 (
        id,
        cat,
        subcat,
        maintenance
    )
    SELECT
        TRIM(id),
        TRIM(cat),
        TRIM(subcat),
        TRIM(maintenance)
    FROM bronze.erp_px_cat_g1v2;

    GET DIAGNOSTICS v_row_count = ROW_COUNT;
    RAISE NOTICE '>> Rows Loaded: %', v_row_count;
    RAISE NOTICE '>> Load Duration: % seconds',
        ROUND(EXTRACT(EPOCH FROM CLOCK_TIMESTAMP() - v_start_time)::NUMERIC, 3);
    RAISE NOTICE '>> -------------';


    RAISE NOTICE '================================================';
    RAISE NOTICE 'Loading Silver Layer is Completed';
    RAISE NOTICE '   - Total Load Duration: % seconds',
        ROUND(EXTRACT(EPOCH FROM CLOCK_TIMESTAMP() - v_batch_start_time)::NUMERIC, 3);
    RAISE NOTICE '================================================';

EXCEPTION
    WHEN OTHERS THEN
        RAISE NOTICE '================================================';
        RAISE NOTICE 'ERROR OCCURRED DURING LOADING SILVER LAYER';
        RAISE NOTICE 'Error Message: %', SQLERRM;
        RAISE NOTICE 'Error State: %', SQLSTATE;
        RAISE NOTICE '================================================';
        RAISE; -- Propagate the original error; do not report false success.
END;
$$;

CALL silver.load_silver();

SELECT
    table_name,
    column_name,
    data_type
FROM information_schema.columns
WHERE table_schema = 'bronze'
ORDER BY table_name, ordinal_position;