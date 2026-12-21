CREATE OR REPLACE PROCEDURE bronze.load_bronze()
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE NOTICE '========================';
    RAISE NOTICE 'Loading Bronze Layer';
    RAISE NOTICE '========================';

    RAISE NOTICE '------------------------';
    RAISE NOTICE 'Loading CRM Tables';
    RAISE NOTICE '------------------------';

    -- CRM Customer Info
    RAISE NOTICE '>> Truncating Table: bronze.crm_cust_info';
    TRUNCATE TABLE bronze.crm_cust_info;

    RAISE NOTICE '>> Inserting Data into Table: bronze.crm_cust_info';
    COPY bronze.crm_cust_info
    FROM 'C:/My_Projects/Data Warehouse Project/datasets/source_crm/cust_info.csv'
    WITH (
        FORMAT CSV,
        HEADER TRUE,
        DELIMITER ','
    );

    -- CRM Product Info
    RAISE NOTICE '>> Truncating Table: bronze.crm_prd_info';
    TRUNCATE TABLE bronze.crm_prd_info;

    RAISE NOTICE '>> Inserting Data into Table: bronze.crm_prd_info';
    COPY bronze.crm_prd_info
    FROM 'C:/My_Projects/Data Warehouse Project/datasets/source_crm/prd_info.csv'
    WITH (
        FORMAT CSV,
        HEADER TRUE,
        DELIMITER ','
    );

    -- CRM Sales Details
    RAISE NOTICE '>> Truncating Table: bronze.crm_sales_details';
    TRUNCATE TABLE bronze.crm_sales_details;

    RAISE NOTICE '>> Inserting Data into Table: bronze.crm_sales_details';
    COPY bronze.crm_sales_details
    FROM 'C:/My_Projects/Data Warehouse Project/datasets/source_crm/sales_details.csv'
    WITH (
        FORMAT CSV,
        HEADER TRUE,
        DELIMITER ','
    );

	RAISE NOTICE '------------------------';
	RAISE NOTICE 'Loading ERP Tables';
	RAISE NOTICE '------------------------';
	
	-- ERP Customer Information
	RAISE NOTICE '>> Truncating Table: bronze.erp_cust_az12';
	TRUNCATE TABLE bronze.erp_cust_az12;
	
	RAISE NOTICE '>> Inserting Data into Table: bronze.erp_cust_az12';
	COPY bronze.erp_cust_az12
	FROM 'C:/My_Projects/Data Warehouse Project/datasets/source_erp/CUST_AZ12.csv'
	WITH (FORMAT CSV, HEADER TRUE, DELIMITER ',');
	
	
	-- ERP Customer Location
	RAISE NOTICE '>> Truncating Table: bronze.erp_loc_a101';
	TRUNCATE TABLE bronze.erp_loc_a101;
	
	RAISE NOTICE '>> Inserting Data into Table: bronze.erp_loc_a101';
	COPY bronze.erp_loc_a101
	FROM 'C:/My_Projects/Data Warehouse Project/datasets/source_erp/LOC_A101.csv'
	WITH (FORMAT CSV, HEADER TRUE, DELIMITER ',');
	
	
	-- ERP Product Categories
	RAISE NOTICE '>> Truncating Table: bronze.erp_px_cat_g1v2';
	TRUNCATE TABLE bronze.erp_px_cat_g1v2;
	
	RAISE NOTICE '>> Inserting Data into Table: bronze.erp_px_cat_g1v2';
	COPY bronze.erp_px_cat_g1v2
	FROM 'C:/My_Projects/Data Warehouse Project/datasets/source_erp/PX_CAT_G1V2.csv'
	WITH (FORMAT CSV, HEADER TRUE, DELIMITER ',');
    RAISE NOTICE '========================';
    RAISE NOTICE 'Bronze Layer Loaded Successfully';
    RAISE NOTICE '========================';
END;
$$;

CALL bronze.load_bronze();