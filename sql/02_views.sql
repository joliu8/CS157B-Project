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

-- Per-seller sales, cancelled orders excluded; sellers with no sales show zeros.
CREATE OR REPLACE VIEW v_seller_sales AS
SELECT s.seller_id,
       s.name AS seller_name,
       COUNT(DISTINCT o.order_id)::INT AS order_count,
       COALESCE(SUM(oi.quantity), 0)::BIGINT AS units_sold,
       COALESCE(SUM(oi.quantity * oi.unit_price), 0)::NUMERIC(14,2) AS revenue
FROM sellers s
LEFT JOIN products p ON p.seller_id = s.seller_id
LEFT JOIN order_items oi ON oi.product_id = p.product_id
LEFT JOIN orders o ON o.order_id = oi.order_id AND o.status <> 'cancelled'
WHERE oi.order_id IS NULL OR o.order_id IS NOT NULL
GROUP BY s.seller_id, s.name;
