- `F.fuse(parts, {mat, blend, detail, bump, paint})` -> Mesh: melts simple parts into ONE smooth skin with painted colors. Use it for
  whatever has one flowing skin (people, animals, creatures, statues, faces, hands, tree trunks with roots, cloth folds, soft food):
  separate balls and capsules that only touch look like a doll with joints. Keep the other functions for hard, thin or mechanical parts
  and for eyes, buttons, claws, whiskers and leaves. A part is one of `{ball: [x, y, z], r: 0.05 or [rx, ry, rz], turn: [ax, ay, az]}`,
  `{path: [[x, y, z, r], ...], flat: 0.6}` (limb, tail, hair strand whose thickness r changes along it; flat thins it along z),
  `{box: [x, y, z], size: [w, h, d], round, turn}`; each has its own `color` and may have `blend` (0.002 crisp seam, 0.02-0.05 flesh),
  `mirror: true` (a second copy at -x) and `cut: true` (carves it out and colors the hollow: mouth, eye sockets, folds). Options: `detail`
  = cells along the longest side (72, at most 120 = about 25,000 vertices), `bump: (x, y, z) => height` under 0.01 for folds or relief,
  `paint: (x, y, z, hex) => hex or null` for stripes, spots and markings, `mat` = F.mat options for the surface, for example
  `{kind: 'leather', rough: 0.7}`. Sizes here assume an object about 1 unit big. Add it with `F.add(root, F.fuse([...]))`.
  Its colors: `paint` and `color` are the final colors, so take them from the photo and keep black and dark coats as dark as the photo
  shows them (never lift them to grey). Fur, hair and feathers: melt the body first, then lay many short tapered strands over it that
  follow the body's flow, most of them in the skin's own color, some darker and only a few slightly lighter, so that the average
  color stays that of the photo.
