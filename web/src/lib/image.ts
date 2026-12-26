export async function downscaleImage(
  file: Blob,
  maxSide = 2000,
  quality = 0.85,
): Promise<Blob> {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("canvas unavailable");
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  const encode = (q: number) =>
    new Promise<Blob>((resolve, reject) =>
      canvas.toBlob(
        (blob) =>
          blob ? resolve(blob) : reject(new Error("image conversion failed")),
        "image/jpeg",
        q,
      ),
    );
  try {
    let result = await encode(quality);
    if (result.size > 8 * 1024 * 1024) result = await encode(0.7);
    if (result.size > 8 * 1024 * 1024) {
      canvas.width = Math.round(canvas.width * 0.75);
      canvas.height = Math.round(canvas.height * 0.75);
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      result = await encode(0.7);
    }
    if (result.size > 8 * 1024 * 1024) throw new Error("image too large");
    return result;
  } finally {
    bitmap.close();
  }
}
