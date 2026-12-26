  F.fuse = function (parts, options = {}) {
    // Melt simple parts into one smooth skin. The parts are mixed as distances on a grid, then the zero surface is meshed.
    const { blend = 0.02, detail = 72, soft = 0.004, bump = null, paint = null } = options;
    if (!Array.isArray(parts) || !parts.length) throw new Error('F.fuse needs a list of parts');
    const colour = new THREE.Color(), tint = new THREE.Color(), turned = new THREE.Euler(), quat = new THREE.Quaternion();
    const list = [];
    const finite = (values, what, at) => {
      if (!values.every(Number.isFinite)) throw new Error(`F.fuse part ${at}: ${what} must be numbers`);
      return values;
    };
    const add = (part, at, side) => {
      const base = { k: Math.max(1e-5, part.blend ?? blend), cut: Boolean(part.cut), own: part.color !== undefined, rgb: colour.set(part.color ?? 0xcccccc).toArray() };
      if (part.path) {
        const points = part.path.map((p) => finite([p[0] * side, p[1], p[2], p[3] ?? part.r ?? 0.02], 'path points [x, y, z, r]', at));
        if (points.length < 2) points.push([...points[0]]);
        const reach = Math.max(...points.map((p) => p[3]));
        const low = [0, 1, 2].map((i) => Math.min(...points.map((p) => p[i])) - reach);
        const high = [0, 1, 2].map((i) => Math.max(...points.map((p) => p[i])) + reach);
        const flat = part.flat ?? 1; // depth of the limb's cross section, compared with its width
        list.push({ ...base, low, high, distance: (x, y, z) => {
          let best = Infinity;
          for (let i = 1; i < points.length; i++) {
            const a = points[i - 1], b = points[i];
            const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2], vx = x - a[0], vy = y - a[1], vz = z - a[2];
            const size = ux * ux + uy * uy + uz * uz;
            const t = size > 0 ? Math.min(1, Math.max(0, (vx * ux + vy * uy + vz * uz) / size)) : 0;
            const s = t * t * (3 - 2 * t);
            const d = Math.hypot(vx - ux * t, vy - uy * t, (vz - uz * t) / flat) - (a[3] + (b[3] - a[3]) * s);
            if (d < best) best = d;
          }
          return best * Math.min(1, flat);
        } });
        return;
      }
      const centre = part.ball ?? part.box;
      if (!centre) throw new Error(`F.fuse part ${at} needs ball, box or path`);
      const [cx, cy, cz] = finite([centre[0] * side, centre[1], centre[2]], 'the centre', at);
      const turn = part.turn ?? [0, 0, 0]; // radians
      const m = new THREE.Matrix4().makeRotationFromQuaternion(quat.setFromEuler(turned.set(turn[0], turn[1] * side, turn[2] * side)).invert()).elements;
      const round = part.round ?? 0.01;
      const half = part.ball
        ? (Array.isArray(part.r) ? part.r : [part.r ?? 0.05, part.r ?? 0.05, part.r ?? 0.05])
        : (part.size ?? [0.1, 0.1, 0.1]).map((v) => v / 2);
      finite(half, 'r or size', at);
      const [hx, hy, hz] = half.map((v) => Math.max(1e-4, v));
      const spread = [0, 1, 2].map((i) => Math.hypot(m[i * 4] * hx, m[i * 4 + 1] * hy, m[i * 4 + 2] * hz) * (part.ball ? 1 : 1.75));
      const c = [cx, cy, cz];
      list.push({ ...base, low: c.map((v, i) => v - spread[i]), high: c.map((v, i) => v + spread[i]), distance: (px, py, pz) => {
        const x = px - cx, y = py - cy, z = pz - cz;
        const qx = m[0] * x + m[4] * y + m[8] * z, qy = m[1] * x + m[5] * y + m[9] * z, qz = m[2] * x + m[6] * y + m[10] * z;
        if (part.ball) {
          const near = Math.hypot(qx / hx, qy / hy, qz / hz), slope = Math.hypot(qx / (hx * hx), qy / (hy * hy), qz / (hz * hz));
          return slope > 1e-9 ? near * (near - 1) / slope : -Math.min(hx, hy, hz);
        }
        const r = Math.min(round, hx, hy, hz), ax = Math.abs(qx) - hx + r, ay = Math.abs(qy) - hy + r, az = Math.abs(qz) - hz + r;
        return Math.hypot(Math.max(ax, 0), Math.max(ay, 0), Math.max(az, 0)) + Math.min(0, Math.max(ax, ay, az)) - r;
      } });
    };
    parts.forEach((part, at) => {
      add(part, at, 1);
      if (part.mirror) add(part, at, -1);
    });
    const solid = list.filter((part) => !part.cut);
    if (!solid.length) throw new Error('F.fuse needs a part that is not a cut');
    const low = [0, 1, 2].map((i) => Math.min(...solid.map((part) => part.low[i])));
    const high = [0, 1, 2].map((i) => Math.max(...solid.map((part) => part.high[i])));
    const longest = Math.max(...high.map((v, i) => v - low[i]));
    const step = longest / Math.min(120, Math.max(16, detail));
    const count = low.map((v, i) => Math.ceil((high[i] - v) / step) + 7);
    const origin = low.map((v) => v - 3 * step);
    const [nx, ny, nz] = count, layer = nx * ny;
    const field = new Float32Array(layer * nz).fill(1e3);
    const join = (a, b, k) => {
      const h = Math.max(0, k - Math.abs(a - b)) / k;
      return Math.min(a, b) - h * h * k / 4;
    };
    const mix = (value, part, d) => (part.cut ? -join(-value, d, part.k) : join(value, d, part.k));
    const ordered = [...solid, ...list.filter((part) => part.cut)];
    for (const part of ordered) {
      const margin = part.k + 2.5 * step;
      const from = part.low.map((v, i) => Math.max(0, Math.floor((v - margin - origin[i]) / step)));
      const to = part.high.map((v, i) => Math.min(count[i] - 1, Math.ceil((v + margin - origin[i]) / step)));
      for (let k = from[2]; k <= to[2]; k++) for (let j = from[1]; j <= to[1]; j++) for (let i = from[0]; i <= to[0]; i++) {
        const at = i + nx * j + layer * k;
        field[at] = mix(field[at], part, part.distance(origin[0] + i * step, origin[1] + j * step, origin[2] + k * step));
      }
    }
    // One vertex in every cell that the surface crosses, one quad for every grid edge that it crosses.
    const cell = new Int32Array(layer * nz).fill(-1), places = [], faces = [];
    const corners = [0, 1, nx, nx + 1, layer, layer + 1, layer + nx, layer + nx + 1];
    const edges = [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]];
    for (let k = 0; k < nz - 1; k++) for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
      const at = i + nx * j + layer * k;
      let inside = 0;
      for (const corner of corners) if (field[at + corner] < 0) inside++;
      if (!inside || inside === 8) continue;
      let x = 0, y = 0, z = 0, hits = 0;
      for (const [a, b] of edges) {
        const p = field[at + corners[a]], q = field[at + corners[b]];
        if (p < 0 === q < 0) continue;
        const t = p / (p - q);
        x += (a & 1) + t * ((b & 1) - (a & 1));
        y += (a >> 1 & 1) + t * ((b >> 1 & 1) - (a >> 1 & 1));
        z += (a >> 2) + t * ((b >> 2) - (a >> 2));
        hits++;
      }
      cell[at] = places.length / 3;
      places.push(origin[0] + (i + x / hits) * step, origin[1] + (j + y / hits) * step, origin[2] + (k + z / hits) * step);
    }
    if (!places.length) throw new Error('F.fuse made no surface: the parts are too small or cut away');
    for (let k = 1; k < nz - 1; k++) for (let j = 1; j < ny - 1; j++) for (let i = 1; i < nx - 1; i++) {
      const at = i + nx * j + layer * k, here = field[at] < 0;
      for (const [next, u, v] of [[1, nx, layer], [nx, layer, 1], [layer, 1, nx]]) {
        if (here === field[at + next] < 0) continue;
        const a = cell[at - u - v], b = cell[at - v], c = cell[at], d = cell[at - u];
        if (here) faces.push(a, b, c, a, c, d);
        else faces.push(a, c, b, a, d, c);
      }
    }
    // Move each vertex onto the exact surface, then read its normal and colour from the parts close to it.
    const total = places.length / 3, normals = new Float32Array(places.length), colours = new Float32Array(places.length);
    const reach = 2 * step + Math.max(...ordered.map((part) => part.k)), blocks = new Map(), size = 6 * step;
    const nearby = (x, y, z) => {
      const key = Math.floor((x - origin[0]) / size) + 64 * (Math.floor((y - origin[1]) / size) + 64 * Math.floor((z - origin[2]) / size));
      let found = blocks.get(key);
      if (!found) {
        const start = [key & 63, key >> 6 & 63, key >> 12].map((v, i) => origin[i] + v * size);
        found = ordered.filter((part) => start.every((v, i) => part.low[i] - reach < v + size && part.high[i] + reach > v));
        blocks.set(key, found);
      }
      return found;
    };
    const value = (near, x, y, z) => {
      let result = 1e3;
      for (const part of near) result = mix(result, part, part.distance(x, y, z));
      return bump ? result - bump(x, y, z) : result;
    };
    const e = 0.35 * step;
    const plain = paint ? new Float32Array(places.length) : null, marks = paint ? new Int32Array(total) : null;
    for (let n = 0; n < total; n++) {
      let x = places[3 * n], y = places[3 * n + 1], z = places[3 * n + 2], gx = 0, gy = 1, gz = 0;
      const near = nearby(x, y, z);
      for (let round = 0; round < 2; round++) {
        const a = value(near, x + e, y - e, z - e), b = value(near, x - e, y - e, z + e);
        const c = value(near, x - e, y + e, z - e), d = value(near, x + e, y + e, z + e);
        gx = a - b - c + d; gy = c + d - a - b; gz = b + d - a - c;
        const length = Math.hypot(gx, gy, gz) || 1;
        gx /= length; gy /= length; gz /= length;
        if (round) break;
        const move = Math.min(step, Math.max(-step, (a + b + c + d) / 4 * Math.min(1, 4 * e / length)));
        x -= gx * move; y -= gy * move; z -= gz * move;
      }
      places[3 * n] = x; places[3 * n + 1] = y; places[3 * n + 2] = z;
      normals.set([gx, gy, gz], 3 * n);
      let first = Infinity;
      const far = near.map((part) => {
        const d = part.distance(x, y, z);
        if (!part.cut && d < first) first = d;
        return d;
      });
      let r = 0, g = 0, b = 0, sum = 0;
      near.forEach((part, i) => {
        if (part.cut) return;
        const weight = Math.max(0, 1 - (far[i] - first) / Math.max(1e-6, soft)) ** 2;
        r += part.rgb[0] * weight; g += part.rgb[1] * weight; b += part.rgb[2] * weight; sum += weight;
      });
      colour.setRGB(r / (sum || 1), g / (sum || 1), b / (sum || 1));
      near.forEach((part, i) => {
        // The wall of a hollow lies inside the solid parts and on the surface of the cut.
        if (part.cut && part.own && Math.abs(far[i]) < 0.6 * step + part.k / 2) colour.lerp(tint.setRGB(...part.rgb), Math.min(1, Math.max(0, -first / step)));
      });
      if (paint) {
        plain.set([colour.r, colour.g, colour.b], 3 * n);
        const other = paint(x, y, z, colour.getHex());
        marks[n] = other === undefined || other === null ? -1 : colour.set(other).getHex();
      }
      colours.set([colour.r, colour.g, colour.b], 3 * n);
    }
    let skin = faces, bends = normals, shades = colours;
    if (paint) {
      // Cut the triangles along the border of each painted marking, so that stripes and spots have clean edges.
      let mixed = 0;
      for (let i = 0; i < faces.length; i += 3) if (marks[faces[i]] !== marks[faces[i + 1]] || marks[faces[i]] !== marks[faces[i + 2]]) mixed++;
      if (mixed && mixed < 0.35 * faces.length / 3) {
        skin = []; bends = Array.from(normals); shades = Array.from(colours);
        const halves = new Map(), at = [0, 0, 0], base = new THREE.Color();
        const between = (list, p, q, t, i) => list[3 * p + i] * (1 - t) + list[3 * q + i] * t;
        const halve = (a, b) => {
          const p = Math.min(a, b), q = Math.max(a, b), key = p * total + q;
          let pair = halves.get(key);
          if (!pair) {
            let from = 0, to = 1;
            for (let round = 0; round < 6; round++) {
              const t = (from + to) / 2;
              for (let i = 0; i < 3; i++) at[i] = between(places, p, q, t, i);
              base.setRGB(between(plain, p, q, t, 0), between(plain, p, q, t, 1), between(plain, p, q, t, 2));
              const other = paint(at[0], at[1], at[2], base.getHex());
              if ((other === undefined || other === null ? -1 : tint.set(other).getHex()) === marks[p]) from = t; else to = t;
            }
            const t = (from + to) / 2;
            pair = [p, q].map((side) => {
              const index = places.length / 3;
              for (let i = 0; i < 3; i++) at[i] = between(places, p, q, t, i);
              places.push(...at);
              for (let i = 0; i < 3; i++) bends.push(between(normals, p, q, t, i));
              if (marks[side] < 0) for (let i = 0; i < 3; i++) shades.push(between(plain, p, q, t, i));
              else shades.push(colours[3 * side], colours[3 * side + 1], colours[3 * side + 2]);
              return index;
            });
            halves.set(key, pair);
          }
          return a === p ? pair : [pair[1], pair[0]];
        };
        for (let i = 0; i < faces.length; i += 3) {
          let a = faces[i], b = faces[i + 1], c = faces[i + 2];
          if (marks[a] === marks[c] && marks[a] !== marks[b]) [a, b, c] = [b, c, a];
          else if (marks[a] === marks[b] && marks[a] !== marks[c]) [a, b, c] = [c, a, b];
          if (marks[a] === marks[b]) { skin.push(a, b, c); continue; }
          if (marks[b] !== marks[c]) {
            const [ab, ba] = halve(a, b), [bc, cb] = halve(b, c), [ca, ac] = halve(c, a);
            skin.push(a, ab, ac, b, bc, ba, c, ca, cb, ab, bc, ca);
            continue;
          }
          const [ownB, farB] = halve(a, b), [ownC, farC] = halve(a, c);
          skin.push(a, ownB, ownC, farB, b, c, farB, c, farC);
        }
      }
    }
    const all = places.length / 3;
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(places, 3));
    geometry.setAttribute('normal', new THREE.Float32BufferAttribute(bends, 3));
    geometry.setAttribute('color', new THREE.Float32BufferAttribute(shades, 3));
    // One seamless slanted projection, so that a surface kind such as fur can be laid over the painted colours.
    const flat = new Float32Array(2 * all);
    for (let n = 0; n < all; n++) {
      flat[2 * n] = (places[3 * n] + 0.6 * places[3 * n + 2]) / longest;
      flat[2 * n + 1] = (places[3 * n + 1] + 0.35 * places[3 * n + 2]) / longest;
    }
    geometry.setAttribute('uv', new THREE.BufferAttribute(flat, 2));
    geometry.setIndex(skin);
    const material = F.mat(0xffffff, { rough: 0.7, ...options.mat }).clone();
    material.vertexColors = true;
    return new THREE.Mesh(geometry, material);
  };
