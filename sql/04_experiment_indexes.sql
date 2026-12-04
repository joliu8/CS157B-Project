-- Demo state: the best index for each experiment. Re-runnable.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- E1: order history of a customer, newest first
CREATE INDEX IF NOT EXISTS idx_orders_customer_date ON orders (customer_id, order_date DESC);

-- E2: category + price range
CREATE INDEX IF NOT EXISTS idx_products_cat_price ON products (category_id, price);

-- E3: keyword search
CREATE INDEX IF NOT EXISTS idx_products_name_trgm ON products USING gin (name gin_trgm_ops);

-- E5: covering indexes for the top-sellers report
CREATE INDEX IF NOT EXISTS idx_orders_date_cov ON orders (order_date) INCLUDE (order_id, status);
CREATE INDEX IF NOT EXISTS idx_order_items_product_cov ON order_items (product_id) INCLUDE (quantity, unit_price);

-- E6: partial index for the rare status
CREATE INDEX IF NOT EXISTS idx_orders_pending ON orders (status) WHERE status = 'pending';
