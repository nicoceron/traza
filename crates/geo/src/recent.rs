//! Keeps the answers that were used last, up to a weight. Every key names the edition it was read
//! from, so an answer never goes stale: it is only forgotten.

use std::collections::HashMap;

use parking_lot::Mutex;

pub struct Recent<V> {
    most: usize,
    held: Mutex<Held<V>>,
}

struct Held<V> {
    /// Goes up with every use, so the smallest one was used longest ago.
    clock: u64,
    weight: usize,
    items: HashMap<String, Item<V>>,
}

struct Item<V> {
    used: u64,
    weight: usize,
    value: V,
}

impl<V: Clone> Recent<V> {
    pub fn new(most: usize) -> Self {
        Self { most, held: Mutex::new(Held { clock: 0, weight: 0, items: HashMap::new() }) }
    }

    pub fn get(&self, key: &str) -> Option<V> {
        let mut held = self.held.lock();
        held.clock += 1;
        let clock = held.clock;
        let item = held.items.get_mut(key)?;
        item.used = clock;
        Some(item.value.clone())
    }

    pub fn put(&self, key: String, value: V, weight: usize) {
        let mut held = self.held.lock();
        held.clock += 1;
        let used = held.clock;
        if let Some(old) = held.items.insert(key, Item { used, weight, value }) {
            held.weight -= old.weight;
        }
        held.weight += weight;
        while held.weight > self.most {
            let oldest = held.items.iter().min_by_key(|(_, item)| item.used);
            let Some(key) = oldest.map(|(key, _)| key.clone()) else { break };
            if let Some(old) = held.items.remove(&key) {
                held.weight -= old.weight;
            }
        }
    }
}
