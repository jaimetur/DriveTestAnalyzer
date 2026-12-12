// The voice of the narrator of the demo videos: Kokoro-82M (Apache-2.0), a neural voice that runs offline on the CPU.
// Reads from stdin a JSON list of {text, file[, voice, speed]} and writes each phrase as a WAV (24 kHz).
// The model is kept in models/ (the Docker image downloads it when it is built: `node speak.js --download`).
'use strict';

const fs = require('fs');
const path = require('path');

const MODEL = 'onnx-community/Kokoro-82M-v1.0-ONNX';
// The voice of each language (all of Kokoro's own, shipped with kokoro-js) and the espeak language of its phonemes.
const VOICES = {
  en: { voice: process.env.DTA_DEMO_VOICE || 'bm_george' },
  es: { voice: 'ef_dora', espeak: 'es' },
  fr: { voice: 'ff_siwis', espeak: 'fr-fr' },
  it: { voice: 'if_sara', espeak: 'it' },
  pt: { voice: 'pf_dora', espeak: 'pt-br' },
};
const VOICE = VOICES.en.voice;
// Spanish of Spain (es-ES), beside the Latin American Spanish of Kokoro: a Piper voice (MIT, rhasspy/piper-voices,
// es_ES-sharvard-medium, speaker 0) run with the same onnxruntime, from its model in models/piper.
const PIPER_ES = { model: path.join(__dirname, 'models', 'piper', 'es_ES-sharvard-medium.onnx'), speaker: 0 };

function wav(samples, rate) {
  const data = Buffer.alloc(samples.length * 2);
  samples.forEach((value, index) => data.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(value * 32767))), index * 2));
  const header = Buffer.alloc(44);
  header.write('RIFF', 0); header.writeUInt32LE(36 + data.length, 4); header.write('WAVE', 8); header.write('fmt ', 12);
  header.writeUInt32LE(16, 16); header.writeUInt16LE(1, 20); header.writeUInt16LE(1, 22); header.writeUInt32LE(rate, 24);
  header.writeUInt32LE(rate * 2, 28); header.writeUInt16LE(2, 32); header.writeUInt16LE(16, 34); header.write('data', 36);
  header.writeUInt32LE(data.length, 40);
  return Buffer.concat([header, data]);
}

// A phrase in the Piper voice: its phonemes (with their punctuation and the English names already given English
// phonemes) as the ids of the model.
// (Said in one go, the voice runs its sentences together: each sentence is said on its own, with a real pause after it.
// Its commas stay inside the sentence, where the voice pauses briefly on its own: said apart, it spoke in bursts.)
const PIPER_PAUSES = [[/[.!?…]+$/, 0.4], [/[,;:—]+$/, 0.17]];
async function piper(phonemes, file, speed) {
  const ort = require('onnxruntime-node');
  const config = JSON.parse(fs.readFileSync(`${PIPER_ES.model}.json`, 'utf8'));
  piper.session = piper.session || await ort.InferenceSession.create(PIPER_ES.model);
  const map = config.phoneme_id_map;
  const inference = config.inference || {};
  const rate = config.audio.sample_rate;
  const say = async (part) => {
    const ids = [...map['^'], ...map._];
    for (const symbol of part) {
      if (map[symbol]) ids.push(...map[symbol], ...map._);
    }
    ids.push(...map.$);
    const feeds = {
      input: new ort.Tensor('int64', BigInt64Array.from(ids.map(BigInt)), [1, ids.length]),
      input_lengths: new ort.Tensor('int64', BigInt64Array.from([BigInt(ids.length)]), [1]),
      scales: new ort.Tensor('float32', Float32Array.from([inference.noise_scale ?? 0.667, (inference.length_scale ?? 1) / (speed || 1),
        inference.noise_w ?? 0.8]), [3]),
    };
    if ((config.num_speakers || 1) > 1) feeds.sid = new ort.Tensor('int64', BigInt64Array.from([BigInt(PIPER_ES.speaker)]), [1]);
    return Array.from((await piper.session.run(feeds)).output.data);
  };
  // (A comma between two clauses of three words or more is a pause of its own; the commas of a list, "los CDR, ajustes,
  // diseños", stay inside the clause, which the voice says whole.)
  const words = (text) => text.replace(/[,;:—.!?…¡¿]/g, ' ').trim().split(/\s+/).filter(Boolean).length;
  const parts = [];
  for (const sentence of phonemes.match(/[^.!?…]+[.!?…]*/g) || [phonemes]) {
    const clauses = sentence.match(/[^,;:—]+[,;:—]*/g) || [sentence];
    let current = '';
    clauses.forEach((clause, index) => {
      current += clause;
      const rest = clauses.slice(index + 1).join('');
      if (index === clauses.length - 1 || (words(current) >= 3 && words(clauses[index + 1]) >= 3 && words(rest) >= 3)) {
        parts.push(current);
        current = '';
      }
    });
  }
  const samples = [];
  for (const raw of parts) {
    const part = raw.trim();
    if (!part.replace(/[,;:—.!?…¡¿\s]/g, '')) continue;
    for (const sample of await say(part)) samples.push(sample);  // (a long sentence overflows push(...))
    const pause = (PIPER_PAUSES.find(([pattern]) => pattern.test(part)) || [null, 0])[1];
    for (let index = 0; index < Math.round(pause * rate); index += 1) samples.push(0);
  }
  // (The last pause is the line's own: the video adds its own between lines.)
  let last = samples.length;
  while (last > 0 && samples[last - 1] === 0) last -= 1;
  fs.writeFileSync(file, wav(samples.slice(0, last), rate));
}

async function load() {
  const transformers = await import('@huggingface/transformers');
  transformers.env.cacheDir = path.join(__dirname, 'models');
  transformers.env.allowRemoteModels = process.argv.includes('--download') || !fs.existsSync(path.join(__dirname, 'models', MODEL));
  const { KokoroTTS } = await import('kokoro-js');
  return KokoroTTS.from_pretrained(MODEL, { dtype: 'q8', device: 'cpu' });
}

async function main() {
  const tts = await load();
  if (process.argv.includes('--download')) {
    const audio = await tts.generate('Ready.', { voice: VOICE });
    if (!audio.audio.length) throw new Error('The voice said nothing.');
    return;
  }
  const items = JSON.parse(fs.readFileSync(0, 'utf8'));
  const { execFileSync } = require('child_process');
  // The phonemes of the other languages come from espeak-ng (the phonemizer of kokoro-js has English only), which drops
  // the punctuation: it is put back between the clauses, so the voice pauses at each comma and stops at each full stop.
  // The English names of the interface in a line (``terms``, as the English line says them) are given English phonemes.
  // (Words written in capitals that are said as words, not spelled: GAP.)
  const WORDS = /\b(GAP)\b/g;
  const espeak = (text, voice) => execFileSync('espeak-ng', ['-q', '--ipa=3', '-v', voice, text.replace(WORDS, (word) => word.toLowerCase())], { encoding: 'utf8' })
    .replace(/_/g, '').split('\n').map((line) => line.trim()).filter(Boolean).join(' ');
  const PUNCTUATION = /([,;:.!?¡¿…—]+)/;
  const clauses = (text, voice) => text.split(PUNCTUATION).map((part) => {
    if (!part.trim()) return '';
    if (PUNCTUATION.test(part) && part.replace(PUNCTUATION, '') === '') return part.trim();
    return espeak(part, voice);
  }).filter(Boolean).join(' ').replace(/\s+([,;:.!?…])/g, '$1');
  // An English name said by a voice of another language: its English phonemes with the sounds that voice has, as a
  // speaker of that language says it (Workspace: "uórkspeis"), not the English vowels it would read as letters. (Spanish
  // takes the American phonemes, which keep their r: Center is "sénter".)
  const ACCENT = [['ɾ', 't'], ['ᵻ', 'e'], ['e\u200dɪ', 'ei'], ['a\u200dɪ', 'ai'], ['ə\u200dʊ', 'ou'], ['a\u200dʊ', 'au'], ['ɔ\u200dɪ', 'oi'], ['eə', 'eɾ'], ['ɪə', 'iɾ'],
    ['ɚ', 'eɾ'], ['ɜː', 'eɾ'], ['ɑː', 'a'], ['ɔː', 'o'], ['iː', 'i'], ['uː', 'u'], ['ː', ''], ['\u200d', ''], ['ɪ', 'i'], ['æ', 'a'], ['ʌ', 'a'],
    ['ɒ', 'o'], ['ʊ', 'u'], ['ɐ', 'a'], ['ə', 'a'], ['ɛ', 'e'], ['ɹ', 'ɾ'], ['ɡ', 'g'], ['ŋ', 'n'], ['dʒ', 'tʃ'], ['ʒ', 'ʃ'], ['ɔ', 'o'],
    ['ð', 'd'], ['z', 's'], ['v', 'b'], ['h', 'x'], ['ɾɾ', 'ɾ']];
  // (The Piper voice learnt the diphthongs as espeak writes them in Spanish, eɪ, aɪ, aʊ, oɪ: "ei" it says "i".)
  const PIPER_DIPHTHONGS = [['ei', 'eɪ'], ['ai', 'aɪ'], ['au', 'aʊ'], ['oi', 'oɪ'], ['ou', 'oʊ']];
  const accented = (phonemes, voice, isPiper = false) => {
    if (voice !== 'es') return phonemes;
    // (A word starting with the j of "generate" says it as the y of "yo"; elsewhere as the ch of "manage". The er of
    // "work" is "or", elsewhere "er": "version".)
    const said = ACCENT.reduce((text, [from, to]) => text.split(from).join(to), phonemes.replace(/(^|[\s,ˈˌ])d\u200d?ʒ/g, '$1ʝ').replace(/w([ˈˌ]?)ɜː/g, 'w$1oɹ'));
    return isPiper ? PIPER_DIPHTHONGS.reduce((text, [from, to]) => text.split(from).join(to), said) : said;
  };
  const phonemize = (text, voice, terms = [], isPiper = false) => {
    const wanted = [...terms].filter(Boolean).sort((a, b) => b.length - a.length);
    if (!wanted.length) return [clauses(text.replace(/\s*&\s*/g, { es: ' y ', 'fr-fr': ' et ', it: ' e ', 'pt-br': ' e ' }[voice] || ' and '), voice)];
    const pattern = new RegExp(`(${wanted.map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`);
    // ("&" is said "and" in an English name, and as the word of the language elsewhere.)
    const AND = { es: ' y ', 'fr-fr': ' et ', it: ' e ', 'pt-br': ' e ' };
    return [text.split(pattern).map((part) => (wanted.includes(part) ? accented(espeak(part.replace(/\s*&\s*/g, ' and '), voice === 'es' ? 'en-us' : 'en-gb'), voice, isPiper)
      : clauses(part.replace(/\s*&\s*/g, AND[voice] || ' and '), voice)))
      .filter(Boolean).join(' ').replace(/\s+([,;:.!?…])/g, '$1')];  // (a name right before a comma ends with it, as one word)
  };
  // (`node speak.js --phonemes`: the phonemes each phrase would be said with, to check its pauses and English names.)
  if (process.argv.includes('--phonemes')) {
    for (const item of items) console.log(JSON.stringify(phonemize(item.text, (VOICES[item.lang === 'es-ES' ? 'es' : item.lang] || {}).espeak || 'en-gb', item.terms || [], item.lang === 'es-ES').join(' ')));
    return;
  }
  for (const item of items) {
    if (item.lang === 'es-ES') {
      await piper(phonemize(item.text, 'es', item.terms || [], true).join(' '), item.file, item.speed);
      continue;
    }
    const language = VOICES[item.lang || 'en'] || VOICES.en;
    let audio;
    if (!language.espeak) {
      audio = await tts.generate(item.text, { voice: item.voice || language.voice, speed: item.speed || 1 });
    } else {
      // Other languages: their phonemes from espeak, then the same model with the voice of the language.
      const phonemes = phonemize(item.text, language.espeak, item.terms || []).join(' ');
      const { input_ids: ids } = tts.tokenizer(phonemes, { truncation: true });
      audio = await tts.generate_from_ids(ids, { voice: item.voice || language.voice, speed: item.speed || 1 });
    }
    await audio.save(item.file);
  }
  fs.writeFileSync(`${items.at(-1).file}.done`, '');
}

main().then(() => process.exit(0)).catch((error) => { console.error(error.stack || String(error)); process.exit(1); });
