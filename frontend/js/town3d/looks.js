// A look for a resident residents.json never knew (someone who moved in, an adopted
// child): made once, by rule, from who they are -- id (a stable hash picks hair and
// clothes), gender, age (a child is small, the old stoop and may carry a cane) and
// occupation (the prop). The same person always gets the same look, on every screen.
import {personOf} from '../names.js';

const HAIR = {
  female: ['long', 'ponytail', 'bun', 'bob', 'side'],
  male: ['short', 'messy', 'side', 'buzz', 'mop'],
};
const HAIR_COLOR = ['#2a211d', '#3b2a26', '#4a3426', '#6b4a2f', '#1e1a24', '#5a3a2a'];
const GREY = ['#b9b4ae', '#9a958f', '#d6d2cc'];
const BOTTOM = ['#3f3d4c', '#4a4038', '#2f4a5a', '#514a3c', '#3a4650', '#5a4a52'];
const SHOES = ['#5b3a2e', '#3a2e28', '#2a2e36', '#4a3a30'];
const PROP = {'Shop Owner': {kind: 'apron', color: '#f2e4cf'}, 'Cafe Owner': {kind: 'apron', color: '#f2e4cf'},
  'Market Vendor': {kind: 'bag', color: '#b98a4e'}, 'Office Worker': {kind: 'satchel', color: '#6a5a4a'},
  'Gardener': {kind: 'toolbelt', color: '#7a5a3a'}, 'Freelancer': {kind: 'backpack', color: '#56708a'},
  'Child': {kind: 'backpack', color: '#e0a04a'}};

function rng(id) {   // a small deterministic stream per person
  let h = 2166136261; for (const c of id) { h ^= c.charCodeAt(0); h = Math.imul(h, 16777619); }
  return () => { h ^= h << 13; h ^= h >>> 17; h ^= h << 5; return ((h >>> 0) % 10000) / 10000; };
}
const pick = (r, list) => list[Math.floor(r() * list.length) % list.length];

export function lookFor(id, FS) {
  if (FS.residents[id]) return FS.residents[id];
  const p = personOf(id); if (!p) return FS.placeholder || Object.values(FS.residents)[0];   // not on the roster yet: decided when they are
  const r = rng(id), age = p.age || 30, child = age < 18, old = age >= 62;
  const cfg = {
    _who: `${age}, ${p.occupation || ''} (generated)`,
    hair: {style: pick(r, HAIR[p.gender] || HAIR.male), color: old ? pick(r, GREY) : pick(r, HAIR_COLOR)},
    top: 'main', bottom: pick(r, BOTTOM), shoes: pick(r, SHOES),
    height: child ? 0.6 + Math.min(12, Math.max(5, age)) * 0.018 : (p.gender === 'female' ? 0.95 : 1.0) + r() * 0.07,
    build: child ? 0.86 : 0.92 + r() * 0.2,
    stoop: old ? 0.1 + r() * 0.08 : 0,
    extras: [],
  };
  const prop = PROP[p.occupation]; if (prop) cfg.extras.push(prop);
  if (age >= 68) cfg.extras.push({kind: 'cane', color: '#6b4a2f'});
  FS.residents[id] = cfg;
  return cfg;
}
