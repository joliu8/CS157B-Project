-- place_order: atomically create an order, snapshot prices, decrement stock.
-- p_items: [{"product_id": int, "quantity": int}, ...]
CREATE OR REPLACE FUNCTION place_order(p_customer_id BIGINT, p_items JSONB)
RETURNS BIGINT
LANGUAGE plpgsql AS $$
DECLARE
    v_order_id BIGINT;
    v_item     RECORD;
    v_found    INT;
BEGIN
    IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array'
       OR jsonb_array_length(p_items) = 0 THEN
        RAISE EXCEPTION 'order must contain at least one item';
    END IF;

    CREATE TEMP TABLE IF NOT EXISTS _po_items (
        product_id BIGINT, quantity INT) ON COMMIT DROP;
    TRUNCATE _po_items;
    INSERT INTO _po_items
    SELECT (e->>'product_id')::BIGINT, (e->>'quantity')::INT
    FROM jsonb_array_elements(p_items) e;

    IF EXISTS (SELECT 1 FROM _po_items WHERE product_id IS NULL OR quantity IS NULL) THEN
        RAISE EXCEPTION 'each item needs product_id and quantity';
    END IF;
    IF EXISTS (SELECT 1 FROM _po_items WHERE quantity <= 0) THEN
        RAISE EXCEPTION 'quantity must be positive';
    END IF;
    IF EXISTS (SELECT 1 FROM _po_items GROUP BY product_id HAVING COUNT(*) > 1) THEN
        RAISE EXCEPTION 'duplicate product in order';
    END IF;

    INSERT INTO orders(customer_id, order_date, status)
    VALUES (p_customer_id, now(), 'pending')
    RETURNING order_id INTO v_order_id;

    v_found := 0;
    -- Lock in product_id order so concurrent orders cannot deadlock.
    FOR v_item IN
        SELECT p.product_id, p.price, p.stock, i.quantity
        FROM _po_items i
        JOIN products p ON p.product_id = i.product_id
        ORDER BY p.product_id
        FOR UPDATE OF p
    LOOP
        v_found := v_found + 1;
        IF v_item.stock < v_item.quantity THEN
            RAISE EXCEPTION 'insufficient stock for product % (have %, need %)',
                v_item.product_id, v_item.stock, v_item.quantity;
        END IF;
        UPDATE products SET stock = stock - v_item.quantity
        WHERE product_id = v_item.product_id;
        INSERT INTO order_items(order_id, product_id, quantity, unit_price)
        VALUES (v_order_id, v_item.product_id, v_item.quantity, v_item.price);
    END LOOP;

    IF v_found <> (SELECT COUNT(*) FROM _po_items) THEN
        RAISE EXCEPTION 'unknown product in order';
    END IF;

    RETURN v_order_id;
END;
$$;
