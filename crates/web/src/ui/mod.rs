//! Design system. Slices build pages from these pieces and write no CSS of their own.

pub mod chart;
mod data;
mod form;
mod page;
mod parts;
mod state;
mod unsent;

pub use data::{
    Cell, Column, Table, cell, facts, facts_lines, figures, num, pager, pager_for, table,
};
pub use form::{
    Choice, Field, check, choices, date, decimal, email, file, form, hidden, money, multi, number,
    password, radios, search, select, submit, swap_form, tel, text, textarea, url_field, when,
};
pub use page::{HelpStatus, Live, LiveStatus, Origin, Page, Section, fault_page};
pub use parts::{
    Item, Tab, btn, button_dialog, chips, copy, dialog, empty, figure_list, history, items,
    link_btn, main_btn, menu, more, note, notice, small_btn, steps, tabs,
};
pub use state::{Line, Mark, Tone, legend, line, line_with, mark};
pub use unsent::{Autosave, Left, autosave_form, guarded_form};
