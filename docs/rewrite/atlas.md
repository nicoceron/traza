# atlas

`crates/atlas`, port 3921. It says what each of the 22,120 public sources is, what every column
means, how sure that is, what it shares with other tables and which rows could ever be brought.
It never downloads a row.

## Where the meaning lives

Everything is text in `crates/atlas/model/`, and the head of each file explains its lines.

| File | What it decides |
|---|---|
| `things.txt`, `traits.txt` | The words of the ontology: what a column talks about and what it says of it |
| `phrases.txt` | Names fixed by a law, a form or a national system. The longest one found in a name wins |
| `within.txt` | Names whose meaning depends on the class of the table |
| `records.txt`, `reviewed.txt` | What one row of a table is, by rule and by hand |
| `columns.txt` | Tables read by hand, column by column. It wins over every rule |
| `words.txt`, `spanish.txt`, `written.txt` | Spelling: variants, words that are right, accents |
| `offices.txt` | Tables that the portal credits to an office that is not theirs |
| `layers.txt`, `services.txt`, `portals.txt` | Maps and portals |
| `synonyms.txt` | Only for the search |

A reading is `thing.trait@qualifier #conversion`, with `!personal`, `!mixed` (a company in some rows
and a person in others) or `!sensitive` when it applies. `contrato.valor@pagado #dinero` is the money
paid of a contract.

The names are read first. Then the whole table says what no single name can:

- Sex, age, origin, income group and disability belong to who the table is about: the patient, the
  student, the victim, or the person captured when the column says so.
- "No.", "ID" and "Consecutivo" number the rows. They never join two tables.
- Two columns that read the same are told apart by the words that differ in their names.
- The date of a row is when it happened. The day the data was cut or loaded counts only when there
  is no other, except in accounts.
- The town of a row is where it happened or where the person lives, never where they were born or
  got a document. A register of births is the exception.

## Checking tables by hand

```
cargo run -p traza-atlas --example check -- pending 60       # most used tables nobody has read
cargo run -p traza-atlas --example check -- rpmr-utcd …      # their columns beside the reading
cargo run -p traza-atlas --example audit -- dump > before.tsv # every reading, to compare
```

1. Read the title, the description and every column with what its publisher explains.
2. Decide what one row is. If the class is wrong, fix `records.txt` when a rule can say it, and
   `reviewed.txt` when only that title misleads.
3. A column is right when its thing, its trait, its conversion and its privacy are right. The
   qualifier has to tell it apart from its neighbours: two columns of a table never read the same.
4. When a wrong reading comes from a general rule, fix the rule in `phrases.txt` or `within.txt` so
   that every table with that name improves. Then compare the dump: nothing may lose its privacy and
   no right reading may get worse.
5. Write the table in `columns.txt` with only the columns that the rules still read wrong. A table
   listed there counts as checked, columns not listed included, so list it only after reading all.
   `field => literal` keeps the name its office gave when a rule reads more than the name says.
   Tables that share a form share a block: `f789-7hwg qddk-cgux: not people`.
6. When neither the name nor the explanation says what a column is, `literal.<field>` is the right
   answer. Never guess. If the rules read it as something, write `field => literal`.

Privacy errs on the side of the person. Names, documents, addresses, telephones and mails of people
and the plates of cars are `!personal`. Health, origin, belief, orientation and being a victim are
`!sensitive`. A supplier, a taxpayer or an owner who may be a person or a company is `!mixed`. In a
table whose rows are people, say `people` in its first line.
