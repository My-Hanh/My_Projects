WITH table_counts AS (

    SELECT 'crm_cust_info' AS table_name, COUNT(*) AS row_count
    FROM bronze.crm_cust_info

    UNION ALL
    SELECT 'crm_prd_info', COUNT(*)
    FROM bronze.crm_prd_info

    UNION ALL
    SELECT 'crm_sales_details', COUNT(*)
    FROM bronze.crm_sales_details

    UNION ALL
    SELECT 'erp_cust_az12', COUNT(*)
    FROM bronze.erp_cust_az12

    UNION ALL
    SELECT 'erp_loc_a101', COUNT(*)
    FROM bronze.erp_loc_a101

    UNION ALL
    SELECT 'erp_px_cat_g1v2', COUNT(*)
    FROM bronze.erp_px_cat_g1v2
),

quality_checks AS (

    -- Check if tables contain data
    SELECT
        table_name,
        'Empty table' AS check_name,
        CASE WHEN row_count = 0 THEN 1 ELSE 0 END AS error_count,
        'FAILED' AS severity
    FROM table_counts


    -- ================================================
    -- CRM Customer Information
    -- ================================================

    UNION ALL

    SELECT 'crm_cust_info', 'Missing customer IDs',
           COUNT(*), 'WARNING'
    FROM bronze.crm_cust_info
    WHERE cst_id IS NULL

    UNION ALL

    SELECT 'crm_cust_info', 'Duplicate customer IDs',
           COUNT(*), 'WARNING'
    FROM (
        SELECT cst_id
        FROM bronze.crm_cust_info
        WHERE cst_id IS NOT NULL
        GROUP BY cst_id
        HAVING COUNT(*) > 1
    ) AS t

    UNION ALL

    SELECT 'crm_cust_info', 'Missing customer keys',
           COUNT(*), 'WARNING'
    FROM bronze.crm_cust_info
    WHERE cst_key IS NULL OR TRIM(cst_key) = ''

    UNION ALL

    SELECT 'crm_cust_info', 'Unwanted whitespaces',
           COUNT(*), 'WARNING'
    FROM bronze.crm_cust_info
    WHERE cst_firstname <> TRIM(cst_firstname)
       OR cst_lastname <> TRIM(cst_lastname)
       OR cst_key <> TRIM(cst_key)

    UNION ALL

    SELECT 'crm_cust_info', 'Missing gender or marital status',
           COUNT(*), 'WARNING'
    FROM bronze.crm_cust_info
    WHERE cst_gndr IS NULL OR TRIM(cst_gndr) = ''
       OR cst_marital_status IS NULL
       OR TRIM(cst_marital_status) = ''


    -- ================================================
    -- CRM Product Information
    -- ================================================

    UNION ALL

    SELECT 'crm_prd_info', 'Missing product IDs',
           COUNT(*), 'WARNING'
    FROM bronze.crm_prd_info
    WHERE prd_id IS NULL

    UNION ALL

    SELECT 'crm_prd_info', 'Duplicate product IDs',
           COUNT(*), 'WARNING'
    FROM (
        SELECT prd_id
        FROM bronze.crm_prd_info
        WHERE prd_id IS NOT NULL
        GROUP BY prd_id
        HAVING COUNT(*) > 1
    ) AS t

    UNION ALL

    SELECT 'crm_prd_info', 'Missing product keys',
           COUNT(*), 'WARNING'
    FROM bronze.crm_prd_info
    WHERE prd_key IS NULL OR TRIM(prd_key) = ''

    UNION ALL

    SELECT 'crm_prd_info', 'Missing or negative product costs',
           COUNT(*), 'WARNING'
    FROM bronze.crm_prd_info
    WHERE prd_cost IS NULL OR prd_cost < 0

    UNION ALL

    SELECT 'crm_prd_info', 'Invalid product date sequence',
           COUNT(*), 'WARNING'
    FROM bronze.crm_prd_info
    WHERE prd_end_dt < prd_start_dt


    -- ================================================
    -- CRM Sales Details
    -- ================================================

    UNION ALL

    SELECT 'crm_sales_details', 'Missing order numbers',
           COUNT(*), 'WARNING'
    FROM bronze.crm_sales_details
    WHERE sls_ord_num IS NULL OR TRIM(sls_ord_num) = ''

    UNION ALL

    SELECT 'crm_sales_details', 'Missing customer or product references',
           COUNT(*), 'WARNING'
    FROM bronze.crm_sales_details
    WHERE sls_cust_id IS NULL
       OR sls_prd_key IS NULL
       OR TRIM(sls_prd_key) = ''

    UNION ALL

    SELECT 'crm_sales_details', 'Missing or invalid sales amounts',
           COUNT(*), 'WARNING'
    FROM bronze.crm_sales_details
    WHERE sls_sales IS NULL OR sls_sales <= 0

    UNION ALL

    SELECT 'crm_sales_details', 'Missing or invalid quantities',
           COUNT(*), 'WARNING'
    FROM bronze.crm_sales_details
    WHERE sls_quantity IS NULL OR sls_quantity <= 0

    UNION ALL

    SELECT 'crm_sales_details', 'Missing or invalid prices',
           COUNT(*), 'WARNING'
    FROM bronze.crm_sales_details
    WHERE sls_price IS NULL OR sls_price <= 0

    UNION ALL

    SELECT 'crm_sales_details', 'Inconsistent sales calculation',
           COUNT(*), 'WARNING'
    FROM bronze.crm_sales_details
    WHERE ABS(
        sls_sales::NUMERIC - sls_quantity::NUMERIC * sls_price::NUMERIC
    ) > 0.000001

    UNION ALL

    SELECT 'crm_sales_details', 'Missing or zero sales dates',
           COUNT(*), 'WARNING'
    FROM bronze.crm_sales_details
    WHERE sls_order_dt IS NULL
       OR sls_ship_dt IS NULL
       OR sls_due_dt IS NULL
       OR TRIM(sls_order_dt::TEXT) IN ('', '0', '00000000')
       OR TRIM(sls_ship_dt::TEXT) IN ('', '0', '00000000')
       OR TRIM(sls_due_dt::TEXT) IN ('', '0', '00000000')


    -- ================================================
    -- ERP Customer Information
    -- ================================================

    UNION ALL

    SELECT 'erp_cust_az12', 'Missing customer IDs',
           COUNT(*), 'WARNING'
    FROM bronze.erp_cust_az12
    WHERE cid IS NULL OR TRIM(cid) = ''

    UNION ALL

    SELECT 'erp_cust_az12', 'Duplicate customer IDs',
           COUNT(*), 'WARNING'
    FROM (
        SELECT cid
        FROM bronze.erp_cust_az12
        WHERE cid IS NOT NULL
        GROUP BY cid
        HAVING COUNT(*) > 1
    ) AS t

    UNION ALL

    SELECT 'erp_cust_az12', 'Future birthdates',
           COUNT(*), 'WARNING'
    FROM bronze.erp_cust_az12
    WHERE bdate > CURRENT_DATE

    UNION ALL

    SELECT 'erp_cust_az12', 'Missing gender values',
           COUNT(*), 'WARNING'
    FROM bronze.erp_cust_az12
    WHERE gen IS NULL OR TRIM(gen) = ''


    -- ================================================
    -- ERP Customer Location
    -- ================================================

    UNION ALL

    SELECT 'erp_loc_a101', 'Missing customer IDs',
           COUNT(*), 'WARNING'
    FROM bronze.erp_loc_a101
    WHERE cid IS NULL OR TRIM(cid) = ''

    UNION ALL

    SELECT 'erp_loc_a101', 'Missing country values',
           COUNT(*), 'WARNING'
    FROM bronze.erp_loc_a101
    WHERE cntry IS NULL OR TRIM(cntry) = ''

    UNION ALL

    SELECT 'erp_loc_a101', 'Duplicate customer IDs',
           COUNT(*), 'WARNING'
    FROM (
        SELECT cid
        FROM bronze.erp_loc_a101
        WHERE cid IS NOT NULL
        GROUP BY cid
        HAVING COUNT(*) > 1
    ) AS t


    -- ================================================
    -- ERP Product Categories
    -- ================================================

    UNION ALL

    SELECT 'erp_px_cat_g1v2', 'Missing category IDs',
           COUNT(*), 'WARNING'
    FROM bronze.erp_px_cat_g1v2
    WHERE id IS NULL OR TRIM(id) = ''

    UNION ALL

    SELECT 'erp_px_cat_g1v2', 'Duplicate category IDs',
           COUNT(*), 'WARNING'
    FROM (
        SELECT id
        FROM bronze.erp_px_cat_g1v2
        WHERE id IS NOT NULL
        GROUP BY id
        HAVING COUNT(*) > 1
    ) AS t

    UNION ALL

    SELECT 'erp_px_cat_g1v2', 'Missing category or subcategory',
           COUNT(*), 'WARNING'
    FROM bronze.erp_px_cat_g1v2
    WHERE cat IS NULL OR TRIM(cat) = ''
       OR subcat IS NULL OR TRIM(subcat) = ''
)

-- ================================================
-- Quality Check Results
-- ================================================

SELECT
    qc.table_name,
    tc.row_count,
    qc.check_name,
    qc.error_count,
    CASE
        WHEN qc.error_count = 0 THEN 'PASSED'
        ELSE qc.severity
    END AS status
FROM quality_checks qc
JOIN table_counts tc
    ON qc.table_name = tc.table_name
ORDER BY qc.table_name, qc.check_name;