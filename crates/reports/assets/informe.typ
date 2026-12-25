// The report on paper. Its content comes in `informe.json`, as data and never as code.
// The drawing follows the application: a graduated sheet, and lines that say how sure a fact is.

#let paper = json("informe.json")

#let ink = rgb("#14342b")
#let ink-2 = rgb("#456058")
#let ink-3 = rgb("#60776f")
#let hair = rgb("#ccd8d1")
#let edge = rgb("#7a9187")
#let boundary = rgb("#b0176b")
#let river = rgb("#1b659a")
#let contour = rgb("#99500f")
#let green = rgb("#1d7a56")
#let alarm = rgb("#a8241b")
#let series = (
  s1: rgb("#2a8c63"), s2: rgb("#4a93d0"), s3: rgb("#b0176b"), s4: rgb("#c27a2c"), s5: rgb("#7c68c4"),
)
#let tones = (
  plain: (river, rgb("#ebf3f9")), good: (green, rgb("#e6f3ec")), warn: (contour, rgb("#fbf2e8")),
  review: (boundary, rgb("#fbeef5")), bad: (alarm, rgb("#fcefee")),
)

#let side = 104pt
#let gutter = 16pt
#let sheet = 504pt
#let fine = 7.6pt

#set document(title: paper.document, author: paper.issuer)
#set text(font: ("Archivo", "DejaVu Sans Mono"), size: 9.6pt, fill: ink, lang: "es", region: "CO", fallback: false, number-width: "proportional", hyphenate: false)
#set par(leading: .62em, spacing: .85em, justify: false, linebreaks: "optimized")
#set list(marker: text(fill: ink-3)[–], indent: 0pt, body-indent: .7em, spacing: .92em)
#set enum(indent: 0pt, body-indent: .6em, spacing: .92em)
#set page(
  paper: "us-letter",
  margin: (x: 54pt, top: 66pt, bottom: 60pt),
  header: context if counter(page).get().first() > 1 {
    set text(size: fine, fill: ink-2)
    grid(columns: (1fr, auto), column-gutter: 24pt, box(width: 100%, height: 1em, clip: true, paper.title), paper.issuer)
    v(6pt, weak: true)
    line(length: 100%, stroke: .5pt + edge)
  },
  header-ascent: 22pt,
  footer: context {
    set text(size: fine, fill: ink-2)
    grid(
      columns: (1fr, auto), column-gutter: 24pt,
      [#paper.kind. #paper.edition],
      [Página #counter(page).get().first() de #counter(page).final().first()],
    )
  },
  footer-descent: 26pt,
)

// How sure we are of a fact.
#let sure(code) = {
  let (paint, thick, dash, cap) = (
    verified: (green, 2.4pt, none, "butt"),
    rule: (green, 1.5pt, none, "butt"),
    inferred: (river, 1.5pt, (3.6pt, 2.4pt), "butt"),
    literal: (ink-3, 1.8pt, (.01pt, 3pt), "round"),
    review: (boundary, 1.8pt, (5.4pt, 2.4pt, 1.2pt, 2.4pt), "butt"),
    excluded: (contour, 1.5pt, (6.6pt, 3.6pt), "butt"),
  ).at(code, default: (contour, 1.5pt, none, "butt"))
  let y = 3.6pt
  box(width: 21.8pt, height: 7.2pt, baseline: .5pt, if code == "missing" {
    place(line(start: (.6pt, y), end: (6pt, y), stroke: thick + paint))
    place(line(start: (10.8pt, y), end: (16.2pt, y), stroke: thick + paint))
    for x in (7.5pt, 9.3pt) { place(line(start: (x, 1.5pt), end: (x, 5.7pt), stroke: thick + paint)) }
  } else {
    place(line(start: (.6pt, y), end: (16.2pt, y), stroke: (paint: paint, thickness: thick, dash: dash, cap: cap)))
  })
}

// Where something stands.
#let stands(code) = {
  let r = .36em
  let body = if code == "full" {
    circle(radius: r, fill: green)
  } else if code == "half" {
    circle(radius: r, stroke: 1.1pt + ink-2, fill: gradient.linear((ink-2, 0%), (ink-2, 50%), (white, 50%), (white, 100%)))
  } else if code == "due" {
    box(width: 2 * r, height: 2 * r, {
      place(center + horizon, circle(radius: r, stroke: 1.1pt + boundary))
      place(center + horizon, circle(radius: r / 2, fill: boundary))
    })
  } else if code == "stop" {
    box(width: 2 * r, height: 2 * r, {
      place(line(start: (0%, 0%), end: (100%, 100%), stroke: 1.2pt + ink-3))
      place(line(start: (0%, 100%), end: (100%, 0%), stroke: 1.2pt + ink-3))
    })
  } else {
    circle(radius: r, stroke: 1.1pt + ink-2)
  }
  box(width: 2 * r + .45em, baseline: .03em, body)
}

// Digests and identifiers. They break anywhere, and a digest in two halves, so it can be read
// aloud. They are set as another language, because Spanish repeats a hyphen on the next line.
#let loose(letters) = letters.join("\u{200b}")
#let exact(body) = {
  set text(font: "DejaVu Sans Mono", size: .78em, lang: "en")
  let letters = body.clusters()
  if letters.len() == 64 { loose(letters.slice(0, 32)); linebreak(); loose(letters.slice(32)) } else { loose(letters) }
}

// Text as it was written. Dates and amounts stay on one line, and a word longer than its
// column may break anywhere.
#let months = "(ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic)"
#let soft(words) = {
  words
    .replace(regex("(\\d{1,2}) " + months + " (\\d{4})"), it => it.captures.join("\u{a0}"))
    .replace(regex("(\\d) %"), it => it.captures.at(0) + "\u{a0}%")
    .replace("$ ", "$\u{a0}")
    .replace(regex("\\S{30,}"), it => loose(it.text.clusters()))
}

#let words(span) = {
  let look = span.at("look", default: none)
  let said = soft(span.text)
  let set-words = if look == "strong" { strong(said) } else if look == "code" { exact(span.text) } else if look == "small" { text(size: .9em, fill: ink-2, said) } else if look == "muted" { text(fill: ink-2, said) } else { said }
  if "link" in span { link(span.link, text(fill: river, set-words)) } else { set-words }
}

#let symbol(span) = if "line" in span { sure(span.line) } else if "mark" in span { stands(span.mark) }

// A mark that opens a line keeps the rest of its text to its right.
#let runs(spans) = {
  let first = spans.at(0, default: (text: ""))
  let mark = symbol(first)
  if mark != none and spans.len() == 1 {
    grid(columns: (auto, 1fr), mark, words(first))
  } else {
    for span in spans {
      let mark = symbol(span)
      if mark != none { mark; sym.wj }
      words(span)
    }
  }
}

#let graduated(width) = box(width: width, height: 6pt, {
  place(bottom, line(length: 100%, stroke: .5pt + edge))
  let step = 14.4pt
  for at in range(0, int(width / step) + 1) {
    let tall = if calc.rem(at, 5) == 0 { 5.4pt } else { 3pt }
    place(bottom + left, dx: at * step, line(angle: 90deg, length: tall, stroke: .5pt + edge))
  }
})

#let paint(code) = series.at(code, default: ink-2)

#let axes(plot) = {
  let tall = 108pt
  let slots = calc.max(plot.labels.len(), 1)
  let slot = 100% / slots
  set text(size: 7.2pt, fill: ink-2, number-width: "tabular")
  grid(
    columns: (auto, 1fr), column-gutter: 7pt, row-gutter: 5pt,
    box(height: tall, {
      for tick in plot.ticks { place(top + right, dy: tall * (1 - tick.at / 100) - .35em, soft(tick.text)) }
      hide(plot.ticks.map(tick => soft(tick.text)).sorted(key: words => words.len()).last(default: ""))
    }),
    box(width: 100%, height: tall, {
      for (index, tick) in plot.ticks.enumerate() {
        let y = tall * (1 - tick.at / 100)
        place(line(start: (0%, y), end: (100%, y), stroke: .5pt + if index == 0 { edge } else { hair }))
      }
      for post in plot.posts {
        let wide = calc.min(60, 100) * 1%
        place(
          dx: slot * post.slot + slot * 20%, dy: tall * (1 - (post.base + post.height) / 100),
          rect(width: slot * wide, height: tall * post.height / 100, fill: if post.down { series.s4 } else { series.s1 }),
        )
      }
      for stroke in plot.strokes {
        let at((x, y)) = (x * 1%, tall * y / 100)
        if stroke.points.len() == 1 {
          let (x, y) = at(stroke.points.first())
          place(dx: x - 1.5pt, dy: y - 1.5pt, circle(radius: 1.5pt, fill: paint(stroke.color)))
        } else {
          let (first, ..rest) = stroke.points
          place(curve(stroke: (paint: paint(stroke.color), thickness: 1.3pt, cap: "round", join: "round"), curve.move(at(first)), ..rest.map(point => curve.line(at(point)))))
        }
      }
      for dot in plot.dots {
        place(dx: dot.x * 1% - 2.8pt, dy: tall * (1 - dot.y / 100) - 2.8pt, circle(radius: 2.8pt, fill: paint(dot.color), stroke: 1pt + white))
      }
    }),
    [],
    box(width: 100%, height: .8em, for (index, label) in plot.labels.enumerate() {
      if label != "" { place(dx: slot * index + slot / 2, box(width: 0pt, align(center, box(soft(label))))) }
    }),
  )
}

#let ranges(plot) = {
  set text(size: 8.4pt)
  let band(row) = box(width: 100%, height: 18pt, {
    for tick in plot.ticks { place(line(start: (tick.at * 1%, 0%), end: (tick.at * 1%, 100%), stroke: .5pt + hair)) }
    place(dx: row.from * 1%, dy: 5pt, rect(width: row.width * 1%, height: 8pt, radius: 2pt, fill: series.s1.lighten(68%)))
    place(dx: row.middle * 1% - 2.6pt, dy: 6.4pt, circle(radius: 2.6pt, fill: series.s1))
  })
  grid(
    columns: (30%, 1fr), column-gutter: 10pt, align: horizon, inset: (right: 14pt),
    ..plot.rows.map(row => (row.name, band(row))).flatten(),
    [],
    box(width: 100%, height: 1.6em, inset: (top: 5pt), {
      set text(size: 7.2pt, fill: ink-2)
      for tick in plot.ticks { place(dx: tick.at * 1%, box(width: 0pt, align(center, box(soft(tick.text))))) }
    }),
  )
}

#let shares(plot) = grid(
  columns: plot.parts.map(part => calc.max(part.width, .5) * 1fr), column-gutter: 1.2pt,
  ..plot.parts.map(part => block(width: 100%, height: 15pt, radius: 2pt, fill: paint(part.color), inset: (x: 4pt), clip: true, align(horizon, text(size: 7.6pt, fill: white, weight: 640, part.text)))),
)

#let draw(plot) = if plot.shape == "axes" { axes(plot) } else if plot.shape == "ranges" { ranges(plot) } else { shares(plot) }

// A row stays whole unless it is longer than a good part of a page.
#let whole(row) = json.encode(row).len() < 3000

// `inner` sets the blocks of a cell or a value. It is passed in because it uses these too.
#let rows-of(table-data, inner) = {
  let last = table-data.columns.len() - 1
  let named = table-data.columns.any(column => column.name != "")
  let line(row) = {
    let unbroken = whole(row)
    table-data.columns.zip(row).map(((column, blocks)) => table.cell(
      align: if column.number { right } else { left },
      breakable: not unbroken,
      text(number-width: if column.number { "tabular" } else { "proportional" }, inner(blocks, small: true)),
    ))
  }
  set text(size: 8.4pt, stretch: 94%)
  set par(leading: .5em)
  if table-data.caption != "" { block(sticky: true, above: 0pt, below: 3pt, text(size: 8.8pt, weight: 620, table-data.caption)) }
  table(
    columns: table-data.columns.map(column => if column.share == none { auto } else { column.share * 1fr }),
    inset: (x, y) => (top: 5pt, bottom: 5.2pt, left: if x == 0 { 0pt } else { 6pt }, right: if x == last { 0pt } else { 6pt }),
    stroke: (x, y) => (bottom: if named and y == 0 { .7pt + ink } else { .5pt + hair }),
    ..if named {
      (table.header(..table-data.columns.map(column => table.cell(align: bottom + if column.number { right } else { left }, text(size: 7.8pt, weight: 620, fill: ink-2, column.name)))),)
    } else { () },
    ..table-data.rows.map(line).flatten(),
    ..table-data.foot.map(row => line(row).map(it => strong(it))).flatten(),
  )
}

// A name and its value on each line.
#let pairs(rows, inner) = grid(
  columns: (31%, 1fr),
  inset: (x, y) => (y: 4.8pt, right: if x == 0 { 12pt } else { 0pt }),
  stroke: (bottom: .5pt + hair),
  ..rows.map(row => {
    let unbroken = whole(row.value)
    (
      grid.cell(breakable: not unbroken, pad(top: .5pt, text(size: 8.8pt, fill: ink-2, runs(row.name)))),
      grid.cell(breakable: not unbroken, inner(row.value, small: true)),
    )
  }).flatten(),
)

// Short values side by side.
#let facts(rows, inner) = grid(
  columns: calc.min(rows.len(), 3) * (1fr,), column-gutter: 14pt, row-gutter: 12pt,
  ..rows.map(row => grid.cell(breakable: false, {
    block(above: 0pt, below: 5pt, text(size: 8.4pt, fill: ink-2, runs(row.name)))
    text(weight: 500, inner(row.value, small: true))
  })),
)

#let figures(rows, inner) = grid(
  columns: calc.min(rows.len(), 4) * (auto,), column-gutter: 28pt, row-gutter: 13pt,
  ..rows.map(row => grid.cell(breakable: false, {
    block(above: 0pt, below: 5.5pt, text(size: 16pt, weight: 640, tracking: -.02em, inner(row.value, small: true)))
    text(size: 8.4pt, fill: ink-2, runs(row.name))
  })),
)

#let bars(rows) = grid(
  columns: (34%, 1fr, auto), column-gutter: 9pt, row-gutter: 5pt, align: (left + horizon, left + horizon, right + horizon),
  ..rows.map(row => (
    text(size: 8.6pt, row.name),
    rect(width: calc.max(row.share, .4) * 1%, height: 8pt, fill: series.s1),
    text(size: 8.6pt, number-width: "tabular", row.value),
  )).flatten(),
)

// Its numbers go in the annex, so the reading does not stop at every chart.
#let figure-of(item) = block(breakable: false, width: 100%, above: 0pt, below: 0pt, {
  text(weight: 640, item.title)
  if item.note != "" { linebreak(); text(size: 8.4pt, fill: ink-2, item.note) }
  if item.keys.len() > 1 {
    block(above: 7pt, below: 0pt, text(size: 8.2pt, item.keys.map(key => box({ box(width: 6.6pt, height: 6.6pt, radius: 1pt, fill: paint(key.color)); h(4pt); key.name })).join(h(12pt))))
  }
  if item.plot != none { block(above: 11pt, below: 0pt, width: 100%, draw(item.plot)) }
  if item.annex != none {
    let place = label("datos-" + str(item.annex))
    block(above: 8pt, below: 0pt, text(size: 7.6pt, fill: ink-2, link(place)[Datos en la página #context counter(page).at(place).first()]))
  }
})

#let look-of(look, spans) = if look == "ask" {
  set par(leading: .5em)
  text(size: 15pt, weight: 480, tracking: -.008em, runs(spans))
} else if look == "answer" {
  set par(leading: .5em)
  text(size: 15pt, weight: 660, tracking: -.008em, runs(spans))
} else if look == "source" {
  text(size: 8.4pt, fill: ink-2, runs(spans))
} else if look == "small" {
  text(size: .92em, fill: ink-2, runs(spans))
} else { runs(spans) }

#let one(item, inner) = {
  let kind = item.kind
  if kind == "title" {
    heading(level: item.level + 2, runs(item.spans))
  } else if kind == "text" {
    look-of(item.look, item.spans)
  } else if kind == "list" {
    let items = item.items.map(blocks => inner(blocks, small: true))
    if item.ordered { enum(..items) } else { list(..items) }
  } else if kind == "facts" {
    if item.lines { pairs(item.rows, inner) } else { facts(item.rows, inner) }
  } else if kind == "figures" {
    figures(item.rows, inner)
  } else if kind == "timeline" {
    pairs(item.rows, inner)
  } else if kind == "table" {
    rows-of(item, inner)
  } else if kind == "note" {
    let (line, wash) = tones.at(item.tone)
    block(width: 100%, inset: (x: 10pt, y: 8pt), fill: wash, stroke: (left: 2.4pt + line), {
      show heading: set text(size: 9.6pt, stretch: 100%)
      inner(item.blocks, small: true)
    })
  } else if kind == "quote" {
    block(inset: (left: 11pt), stroke: (left: (paint: ink-3, thickness: 1.8pt, dash: (.01pt, 3pt), cap: "round")), inner(item.blocks, small: true))
  } else if kind == "bars" {
    bars(item.rows)
  } else if kind == "code" {
    block(width: 100%, inset: 8pt, fill: rgb("#edf2ee"), text(font: "DejaVu Sans Mono", size: 7.2pt, lang: "en", item.text))
  } else if kind == "chart" {
    figure-of(item)
  }
}

// Air above a block. It belongs to what comes before and after it, not to the block alone.
#let wide = ("table", "chart", "figures", "note", "quote", "bars")
#let air(before, item, small) = {
  let (last, kind) = (before.kind, item.kind)
  let quiet = kind == "text" and item.look in ("source", "small")
  if kind == "title" { if item.level == 2 { 15pt } else if last == "title" { 8pt } else { 23pt } }
  else if small { if quiet { 4.6pt } else { 6.4pt } }
  else if last == "title" { if quiet { 5.8pt } else if kind == "text" { 7.4pt } else { 6pt } }
  else if last == "text" and before.look in ("ask", "answer") { 11pt }
  else if kind in wide or last in wide { 14pt }
  else if kind == "facts" { if item.lines { 6pt } else { 11pt } }
  else if last in ("facts", "timeline") { 11pt }
  else if quiet { 6.4pt }
  else { 9.4pt }
}

#let set-blocks(blocks, small: false) = {
  for (index, item) in blocks.enumerate() {
    let above = if index == 0 { 0pt } else { air(blocks.at(index - 1), item, small) }
    // A title never ends a page, and neither does the line that dates it or says how sure it is.
    let marked = item.kind == "text" and (item.look == "source" or symbol(item.spans.at(0, default: (:))) != none)
    let opens = item.kind == "title" or (marked and index > 0 and blocks.at(index - 1).kind == "title")
    block(above: above, below: 0pt, width: if small { auto } else { 100% }, sticky: opens and index + 1 < blocks.len(), one(item, set-blocks))
  }
}

#show heading: set text(weight: 640)
#show heading: it => block(above: 0pt, below: 0pt, sticky: true, it.body)
#show heading.where(level: 1): set text(size: 25pt, stretch: 112%, tracking: -.018em)
#show heading.where(level: 1): set par(leading: .38em)
#show heading.where(level: 2): set text(size: 8.8pt)
#show heading.where(level: 3): set text(size: 10.8pt, stretch: 104%)
#show heading.where(level: 4): set text(size: 9.2pt)

#graduated(sheet)
#v(10pt, weak: true)
#text(size: 8.8pt)[#text(weight: 640, paper.issuer)#h(1fr)#text(fill: ink-2, paper.edition)]
#v(32pt, weak: true)
#text(size: 9.6pt, fill: ink-2, paper.kind)
#v(11pt, weak: true)
#heading(level: 1, paper.title)
#v(26pt, weak: true)

#let part-of(name, body) = {
  // A part never starts with its name alone at the foot of a page.
  block(breakable: false, height: 72pt, above: 0pt, below: 0pt)
  v(-72pt)
  line(length: 100%, stroke: .5pt + edge)
  block(above: 11pt, below: 21pt, inset: (left: side + gutter), {
    place(dx: -side - gutter, box(width: side, heading(level: 2, name)))
    body
  })
}

// Narrow tables of many rows go side by side.
#let folded(table-data) = {
  let count = table-data.rows.len()
  let sides = if table-data.columns.len() > 3 or count <= 6 { 1 } else if table-data.columns.len() == 2 and count > 24 { 3 } else { 2 }
  let tall = calc.ceil(count / sides)
  block(above: 0pt, below: 0pt, breakable: tall > 16, grid(columns: sides * (1fr,), column-gutter: 24pt, ..range(sides).map(at => {
    rows-of((..table-data, rows: table-data.rows.slice(calc.min(at * tall, count), calc.min((at + 1) * tall, count))), set-blocks)
  })))
}

#for part in paper.parts { part-of(part.name, set-blocks(part.blocks)) }

#if paper.annex.len() > 0 {
  part-of("Datos de las gráficas", for (index, item) in paper.annex.enumerate() {
    let count = item.table.rows.len()
    [#block(above: if index == 0 { 0pt } else { 21pt }, below: 5pt, sticky: true, heading(level: 3, item.title)) #label("datos-" + str(item.number))]
    if count <= 240 { folded(item.table) } else [Son #count filas. Están completas en la página web del informe y en su archivo de datos.]
  })
}

#part-of(paper.last.name, set-blocks(paper.last.blocks))
