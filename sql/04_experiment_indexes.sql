-- Demo state: the best index for each experiment. Re-runnable.

-- E1: order history of a customer, newest first
CREATE INDEX IF NOT EXISTS idx_orders_customer_date ON orders (customer_id, order_date DESC);

-- E2: category + price range
CREATE INDEX IF NOT EXISTS idx_products_cat_price ON products (category_id, price);
