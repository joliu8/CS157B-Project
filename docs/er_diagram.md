# Entity-Relationship Diagram

```mermaid
erDiagram
    CUSTOMERS ||--o{ ORDERS : places
    CUSTOMERS ||--o{ REVIEWS : writes
    SELLERS ||--o{ PRODUCTS : lists
    CATEGORIES ||--o{ PRODUCTS : classifies
    CATEGORIES |o--o{ CATEGORIES : "parent of"
    PRODUCTS ||--o{ ORDER_ITEMS : "appears in"
    ORDERS ||--|{ ORDER_ITEMS : contains
    PRODUCTS ||--o{ REVIEWS : "reviewed in"

    CUSTOMERS {
        bigint customer_id PK
        text email UK
        text full_name
        text city
        text state
        timestamp created_at
    }
    SELLERS {
        bigint seller_id PK
        text name
        text email UK
        text city
        text state
        timestamp created_at
    }
    CATEGORIES {
        bigint category_id PK
        text name UK
        bigint parent_id FK
    }
    PRODUCTS {
        bigint product_id PK
        bigint seller_id FK
        bigint category_id FK
        text name
        text description
        numeric price
        int stock
        timestamp created_at
    }
    ORDERS {
        bigint order_id PK
        bigint customer_id FK
        timestamp order_date
        text status
    }
    ORDER_ITEMS {
        bigint order_id PK, FK
        bigint product_id PK, FK
        int quantity
        numeric unit_price
    }
    REVIEWS {
        bigint review_id PK
        bigint product_id FK
        bigint customer_id FK
        smallint rating
        text body
        timestamp created_at
    }
```

## Normalization note (3NF)

Every table has a single-attribute surrogate key (or, for `order_items`, the
composite key `(order_id, product_id)`), and every non-key attribute depends
on the whole key and nothing but the key. Customer, seller, and category
attributes live in their own tables and are referenced by foreign key, so
there are no transitive dependencies. In particular, `sellers` carries no
`rating_avg` column: an average rating is derived from `reviews` and is
exposed through views instead of being stored.

`order_items.unit_price` is not a redundant copy of `products.price`. It
records the price at the time of purchase, which is a fact about that order
line. If a product's price changes later, historical orders must keep the
price the customer actually paid, so `unit_price` does not functionally
depend on the current `products.price` and storing it does not violate 3NF.
