WITH quality_checks AS (

    -- CRM Customer Information
    SELECT
        'crm_cust_info' AS table_name,
        'Duplicate or missing customer IDs' AS check_name,
        COUNT(*) AS error_count
    FROM (
        SELECT cst_id
        FROM silver.crm_cust_info
        GROUP BY cst_id
        HAVING COUNT(*) > 1 OR cst_id IS NULL
    ) AS t

    UNION ALL

    SELECT 'crm_cust_info', 'Duplicate or missing customer keys', COUNT(*)
    FROM (
        SELECT cst_key
        FROM silver.crm_cust_info
        GROUP BY cst_key
        HAVING COUNT(*) > 1 OR cst_key IS NULL OR cst_key = ''
    ) AS t

    UNION ALL

    SELECT 'crm_cust_info', 'Invalid gender values', COUNT(*)
    FROM silver.crm_cust_info
    WHERE cst_gndr IS NULL
       OR cst_gndr NOT IN ('Male', 'Female', 'n/a')

    UNION ALL

    SELECT 'crm_cust_info', 'Invalid marital status', COUNT(*)
    FROM silver.crm_cust_info
    WHERE cst_marital_status IS NULL
       OR cst_marital_status NOT IN ('Single', 'Married', 'n/a')

    -- CRM Product Information
    UNION ALL

    SELECT 'crm_prd_info', 'Invalid product costs', COUNT(*)
    FROM silver.crm_prd_info
    WHERE prd_cost IS NULL OR prd_cost < 0

    UNION ALL

    SELECT 'crm_prd_info', 'Invalid product dates', COUNT(*)
    FROM silver.crm_prd_info
    WHERE prd_start_dt IS NULL
       OR prd_end_dt < prd_start_dt

    UNION ALL

    SELECT 'crm_prd_info', 'Duplicate or missing product versions', COUNT(*)
    FROM (
        SELECT prd_key, prd_start_dt
        FROM silver.crm_prd_info
        GROUP BY prd_key, prd_start_dt
        HAVING COUNT(*) > 1 OR prd_key IS NULL OR prd_key = ''
    ) AS t

    UNION ALL

    SELECT 'crm_prd_info', 'Multiple active product versions', COUNT(*)
    FROM (
        SELECT prd_key
        FROM silver.crm_prd_info
        WHERE prd_end_dt IS NULL
        GROUP BY prd_key
        HAVING COUNT(*) > 1
    ) AS t

    -- CRM Sales Details
    UNION ALL

    SELECT 'crm_sales_details', 'Invalid sales values', COUNT(*)
    FROM silver.crm_sales_details
    WHERE sls_sales IS NULL OR sls_sales <= 0
       OR sls_quantity IS NULL OR sls_quantity <= 0
       OR sls_price IS NULL OR sls_price <= 0

    UNION ALL

    SELECT 'crm_sales_details', 'Inconsistent sales calculation', COUNT(*)
    FROM silver.crm_sales_details
    WHERE ABS(sls_sales - sls_quantity * sls_price) > 0.000001

    UNION ALL

	SELECT 'crm_sales_details', 'Missing order dates', COUNT(*)
	FROM silver.crm_sales_details
	WHERE sls_order_dt IS NULL
	
	UNION ALL
	
	SELECT 'crm_sales_details', 'Missing shipping dates', COUNT(*)
	FROM silver.crm_sales_details
	WHERE sls_ship_dt IS NULL
	
	UNION ALL
	
	SELECT 'crm_sales_details', 'Missing due dates', COUNT(*)
	FROM silver.crm_sales_details
	WHERE sls_due_dt IS NULL
	
	UNION ALL
	
	SELECT 'crm_sales_details', 'Invalid date sequence', COUNT(*)
	FROM silver.crm_sales_details
	WHERE sls_order_dt > sls_ship_dt
	   OR sls_order_dt > sls_due_dt

    UNION ALL

    SELECT 'crm_sales_details', 'Missing customer reference', COUNT(*)
    FROM silver.crm_sales_details s
    WHERE NOT EXISTS (
        SELECT 1
        FROM silver.crm_cust_info c
        WHERE c.cst_id = s.sls_cust_id
    )

    UNION ALL

    SELECT 'crm_sales_details', 'Missing product reference', COUNT(*)
    FROM silver.crm_sales_details s
    WHERE NOT EXISTS (
        SELECT 1
        FROM silver.crm_prd_info p
        WHERE p.prd_key = s.sls_prd_key
    )

    -- ERP Customer Information
    UNION ALL

    SELECT 'erp_cust_az12', 'Invalid birthdates', COUNT(*)
    FROM silver.erp_cust_az12
    WHERE bdate > CURRENT_DATE

    UNION ALL

    SELECT 'erp_cust_az12', 'Invalid gender values', COUNT(*)
    FROM silver.erp_cust_az12
    WHERE gen IS NULL OR gen NOT IN ('Male', 'Female', 'n/a')

    UNION ALL

    SELECT 'erp_cust_az12', 'Duplicate or missing customer IDs', COUNT(*)
    FROM (
        SELECT cid
        FROM silver.erp_cust_az12
        GROUP BY cid
        HAVING COUNT(*) > 1 OR cid IS NULL OR cid = ''
    ) AS t

    -- ERP Customer Location
    UNION ALL

    SELECT 'erp_loc_a101', 'Missing country values', COUNT(*)
    FROM silver.erp_loc_a101
    WHERE cntry IS NULL OR TRIM(cntry) = ''

    UNION ALL

    SELECT 'erp_loc_a101', 'Duplicate or missing location IDs', COUNT(*)
    FROM (
        SELECT cid
        FROM silver.erp_loc_a101
        GROUP BY cid
        HAVING COUNT(*) > 1 OR cid IS NULL OR cid = ''
    ) AS t

    -- ERP Product Categories
    UNION ALL

    SELECT 'erp_px_cat_g1v2', 'Duplicate or missing category IDs', COUNT(*)
    FROM (
        SELECT id
        FROM silver.erp_px_cat_g1v2
        GROUP BY id
        HAVING COUNT(*) > 1 OR id IS NULL OR id = ''
    ) AS t
)

SELECT
    table_name,
    check_name,
    error_count,
    CASE
        WHEN error_count = 0 THEN 'PASSED'
        WHEN check_name IN (
            'Missing order dates',
            'Missing shipping dates',
            'Missing due dates'
        ) THEN 'WARNING'
        ELSE 'FAILED'
    END AS status
FROM quality_checks
ORDER BY table_name, check_name;
