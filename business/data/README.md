# business/data

```
config/       edit by hand
  rules.md              shop policies (read by fb_read_rules)
  pricing.json          shop name, delivery fees per zone, advance-payment delivery discount
  receipt.bn.txt / .en.txt   receipt templates; a line starting with [discount] [cod] [advance] [express] [note] is shown only then
  fallback.json         message a customer gets when the agent fails twice
  memory_triggers.json  when the model gets the customer file + last chats automatically
products/
  products.csv          code,name,price,stock,category,description,image
  images/               <code>.jpg|png|webp  (or <code>_1.jpg) - sent by product code
orders/
  orders.csv            one row per order: id, created, status, name, phone, address, zone, payment, items, totals, ...
  receipts/             <order id>.txt, the receipt that was sent
customers/    <psid>.md      one Markdown file per customer (named by the Meta page-scoped id)
chats/        <psid>.json    Messenger conversation per customer
uploads/      <psid>/        pictures customers sent
fb_sessions.json             PSID -> agent chat
```

`code` is the number on the product's barcode: a customer's photo is matched to the catalog by it. Keep it unique.

## A customer file

```markdown
---
psid: "30099676469721097"
name: Rafiul Islam
first_contact: 2026-12-07 21:16
last_seen: 2026-12-08 20:52
---
# Rafiul Islam

## Profile
- **Name:** Rafiul Islam · system · 2026-12-08 17:19
## Contact
- **Phone:** 01593849679 · customer · 2026-12-08 20:46
- **Address:** 212/1 njak,dhaka · ⚠ unverified: address looks incomplete · customer · 2026-12-08 20:46
## Preferences
- **Language:** Bangla script · customer · 2026-12-08 17:07
- **Payment:** COD · customer · 2026-12-08 20:52
## Traits
- Asks for delivery-charge cuts and bigger discounts · observed · 2026-12-08 20:40
## Special Terms
- **Discount products:** 50% · owner · 2026-12-08 17:29
## Pending Draft
## Past Orders
| Order | Date | Items | Total (BDT) | Payment | Status |
|---|---|---|---|---|---|
| ORD-261208-001 | 2026-12-08 20:52 | USB-C Charger 65W ×5 | 1685 | cod | new |
## Notes
- Asked for type-C headphones (not in catalog) · customer · 2026-12-08 20:30
## Recent Updates
- 2026-12-08 20:52 · system · Order ORD-261208-001 placed: USB-C Charger 65W ×5 · 1685 BDT · cod
```
Lines may be edited by hand; unknown sections and untagged lines are kept. A changed fact keeps its old value in Recent Updates.
