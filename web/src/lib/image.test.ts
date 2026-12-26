import { afterEach, expect, it, vi } from "vitest";
import { downscaleImage } from "./image";
afterEach(() => vi.restoreAllMocks());
it("downscales the longest image side to about 2000 pixels and closes its bitmap", async () => {
  const close = vi.fn();
  vi.stubGlobal(
    "createImageBitmap",
    vi.fn(async () => ({ width: 4000, height: 2000, close })),
  );
  let encodedSize = 0;
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    drawImage: vi.fn(),
  } as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(function (
    this: HTMLCanvasElement,
    callback,
  ) {
    encodedSize = this.width;
    callback(new Blob(["image"], { type: "image/jpeg" }));
  });
  await downscaleImage(new Blob(["input"]));
  expect(encodedSize).toBe(2000);
  expect(close).toHaveBeenCalledOnce();
});
