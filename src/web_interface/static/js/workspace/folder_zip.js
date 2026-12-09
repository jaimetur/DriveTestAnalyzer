// A folder chosen or dropped in the upload of Workspace becomes one ZIP file, so it is uploaded and processed as one
// dataset (TMA Logs, Layer3 Logs, Smart Orchestrator Exports…) with its subfolders. The ZIP is made in the browser
// without compressing (its files are often ZIP already): each file is read once for its CRC-32, and the ZIP is a Blob
// made of the files themselves, never held in memory.
(() => {
  // A ZIP without ZIP64 holds at most 4 GB.
  const MAX_BYTES = 0xFFFFFFFF;
  const IGNORED = /(^|\/)(\.DS_Store|Thumbs\.db|desktop\.ini|__MACOSX(\/|$)|\._)/i;

  const folderNames = new Map();
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }

  async function crc32(file) {
    let crc = 0xFFFFFFFF;
    const reader = file.stream().getReader();
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      for (let i = 0; i < value.length; i += 1) crc = table[(crc ^ value[i]) & 0xFF] ^ (crc >>> 8);
    }
    return (crc ^ 0xFFFFFFFF) >>> 0;
  }

  function dosDateTime(milliseconds) {
    const date = new Date(milliseconds || Date.now());
    const time = (date.getHours() << 11) | (date.getMinutes() << 5) | Math.floor(date.getSeconds() / 2);
    const day = (Math.max(date.getFullYear() - 1980, 0) << 9) | ((date.getMonth() + 1) << 5) | date.getDate();
    return [time, day];
  }

  /** One ZIP File named ``name`` with the given entries ({file, path}: path inside the ZIP, with / between folders). */
  async function zipEntries(name, entries, onProgress) {
    const encoder = new TextEncoder();
    const parts = [];
    const central = [];
    let offset = 0;
    let done = 0;
    const total = entries.reduce((sum, entry) => sum + entry.file.size, 0);
    if (total > MAX_BYTES) throw new Error(`The folder ${name} has more than 4 GB: zip it before uploading it.`);
    for (const entry of entries) {
      const path = encoder.encode(entry.path);
      const crc = await crc32(entry.file);
      const [time, day] = dosDateTime(entry.file.lastModified);
      const size = entry.file.size;
      const local = new DataView(new ArrayBuffer(30));
      // Local file header: stored (method 0), names in UTF-8 (flag 0x0800).
      [[0, 0x04034b50, 4], [4, 20, 2], [6, 0x0800, 2], [8, 0, 2], [10, time, 2], [12, day, 2], [14, crc, 4],
        [18, size, 4], [22, size, 4], [26, path.length, 2], [28, 0, 2]]
        .forEach(([at, value, bytes]) => (bytes === 4 ? local.setUint32(at, value, true) : local.setUint16(at, value, true)));
      parts.push(local.buffer, path, entry.file);
      const record = new DataView(new ArrayBuffer(46));
      [[0, 0x02014b50, 4], [4, 20, 2], [6, 20, 2], [8, 0x0800, 2], [10, 0, 2], [12, time, 2], [14, day, 2], [16, crc, 4],
        [20, size, 4], [24, size, 4], [28, path.length, 2], [30, 0, 2], [32, 0, 2], [34, 0, 2], [36, 0, 2], [38, 0, 4],
        [42, offset, 4]]
        .forEach(([at, value, bytes]) => (bytes === 4 ? record.setUint32(at, value, true) : record.setUint16(at, value, true)));
      central.push(record.buffer, path);
      offset += 30 + path.length + size;
      if (offset > MAX_BYTES) throw new Error(`The folder ${name} has more than 4 GB: zip it before uploading it.`);
      done += size;
      onProgress?.(done, total);
    }
    const centralSize = central.reduce((sum, part) => sum + (part.byteLength ?? part.length), 0);
    const end = new DataView(new ArrayBuffer(22));
    [[0, 0x06054b50, 4], [4, 0, 2], [6, 0, 2], [8, entries.length, 2], [10, entries.length, 2], [12, centralSize, 4],
      [16, offset, 4], [20, 0, 2]]
      .forEach(([at, value, bytes]) => (bytes === 4 ? end.setUint32(at, value, true) : end.setUint16(at, value, true)));
    const file = new File([...parts, ...central, end.buffer], `${name}.zip`, {type: 'application/zip', lastModified: Date.now()});
    // (The names of its files help to propose the type of the dataset; kept by name and size, as the file list of the
    // picker may hold a copy of the File.)
    folderNames.set(`${file.name}|${file.size}`, entries.map((entry) => entry.path));
    return file;
  }

  /** The files of a folder input (webkitdirectory), grouped by their top folder: {folder: [{file, path}]}. */
  function groupByFolder(files) {
    const groups = new Map();
    for (const file of files) {
      const path = file.webkitRelativePath || file.name;
      if (IGNORED.test(path)) continue;
      const top = path.includes('/') ? path.split('/')[0] : '';
      if (!groups.has(top)) groups.set(top, []);
      groups.get(top).push({file, path});
    }
    return groups;
  }

  /** The files under a dropped folder entry, with their path from that folder (its name first). */
  async function readEntry(entry, prefix = '') {
    if (entry.isFile) {
      const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
      const path = `${prefix}${file.name}`;
      return IGNORED.test(path) ? [] : [{file, path}];
    }
    const reader = entry.createReader();
    const children = [];
    for (;;) {
      const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
      if (!batch.length) break;
      children.push(...batch);
    }
    const nested = await Promise.all(children.map((child) => readEntry(child, `${prefix}${entry.name}/`)));
    return nested.flat();
  }

  /** The files of a drop: each dropped folder as one ZIP, each dropped file as it is. */
  async function filesOfDrop(dataTransfer, onProgress) {
    const entries = Array.from(dataTransfer.items || [])
      .map((item) => (item.kind === 'file' && item.webkitGetAsEntry ? item.webkitGetAsEntry() : null));
    if (!entries.some((entry) => entry?.isDirectory)) return Array.from(dataTransfer.files || []);
    const files = [];
    for (const entry of entries) {
      if (!entry) continue;
      if (entry.isDirectory) {
        const items = (await readEntry(entry)).map((item) => ({...item, path: item.path.split('/').slice(1).join('/')}));
        if (items.length) files.push(await zipEntries(entry.name, items, (done, total) => onProgress?.(entry.name, done, total)));
      } else {
        files.push(...(await readEntry(entry)).map((item) => item.file));
      }
    }
    return files;
  }

  /** The files of a folder input: each top folder as one ZIP. */
  async function filesOfFolderInput(fileList, onProgress) {
    const files = [];
    for (const [folder, items] of groupByFolder(Array.from(fileList || []))) {
      if (!items.length) continue;
      if (!folder) { files.push(...items.map((item) => item.file)); continue; }
      const inside = items.map((item) => ({...item, path: item.path.split('/').slice(1).join('/')}));
      files.push(await zipEntries(folder, inside, (done, total) => onProgress?.(folder, done, total)));
    }
    return files;
  }

  /** The paths of the files of a ZIP made here from a folder (none for any other file). */
  const namesOf = (file) => folderNames.get(`${file?.name}|${file?.size}`) || [];

  window.DriveTestFolderZip = {zipEntries, filesOfDrop, filesOfFolderInput, namesOf};
})();
