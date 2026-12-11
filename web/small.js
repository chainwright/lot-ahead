// r8 (seat 13 P0): the browser shrank a 900x1200 garment photo to a 70 px thumbnail in one step, and a herringbone
// tweed turned into black-and-white noise: the "trust the real photo for colour" anchor showed the wrong colour.
// Each photo is shrunk once with high-quality resampling to 2x its display size and reused everywhere it is small.
const SMALL = {};
function small(src, w = 240) {
  if (!src) return src;
  const k = src + "|" + w, c = SMALL[k];
  if (c) return c.url || src;
  SMALL[k] = { url: "" };
  const img = new Image();
  img.onload = async () => {
    try {
      const h = Math.round(img.naturalHeight * w / img.naturalWidth);
      const bm = await createImageBitmap(img, { resizeWidth: w, resizeHeight: h, resizeQuality: "high" });
      const cv = document.createElement("canvas"); cv.width = w; cv.height = h;
      cv.getContext("2d").drawImage(bm, 0, 0);
      cv.toBlob((b) => { if (b) { SMALL[k].url = URL.createObjectURL(b); if (window.onSmall) window.onSmall(); } }, "image/jpeg", 0.9);
    } catch (_) { SMALL[k].url = src; }
  };
  img.src = src;
  return src;
}
