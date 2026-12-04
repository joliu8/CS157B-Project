-- Read-side views over the baseline schema.

CREATE OR REPLACE VIEW v_product_catalog AS
SELECT p.product_id,
       p.name,
       p.price,
       p.stock,
       p.category_id,
       c.name AS category_name,
       p.seller_id,
       s.name AS seller_name,
       ROUND(r.avg_rating, 2)::NUMERIC AS avg_rating,
       COALESCE(r.review_count, 0)::INT AS review_count
FROM products p
JOIN categories c ON c.category_id = p.category_id
JOIN sellers s ON s.seller_id = p.seller_id
LEFT JOIN (
    SELECT product_id, AVG(rating) AS avg_rating, COUNT(*) AS review_count
    FROM reviews
    GROUP BY product_id
) r ON r.product_id = p.product_id;

-- Per-seller sales, cancelled orders excluded; sellers with no (non-cancelled)
-- sales show zeros.
CREATE OR REPLACE VIEW v_seller_sales AS
SELECT s.seller_id,
       s.name AS seller_name,
       COALESCE(a.order_count, 0)::INT AS order_count,
       COALESCE(a.units_sold, 0)::BIGINT AS units_sold,
       COALESCE(a.revenue, 0)::NUMERIC(14,2) AS revenue
FROM sellers s
LEFT JOIN (
    SELECT p.seller_id,
           COUNT(DISTINCT oi.order_id) AS order_count,
           SUM(oi.quantity) AS units_sold,
           SUM(oi.quantity * oi.unit_price) AS revenue
    FROM order_items oi
    JOIN orders o ON o.order_id = oi.order_id AND o.status <> 'cancelled'
    JOIN products p ON p.product_id = oi.product_id
    GROUP BY p.seller_id
) a ON a.seller_id = s.seller_id;
