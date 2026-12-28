import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BiometricIntro } from "./biometric-intro";
import { LocaleProvider } from "./locale-provider";

describe("BiometricIntro", () => {
  afterEach(() => {
    sessionStorage.clear();
    document.documentElement.removeAttribute("dir");
    document.documentElement.removeAttribute("lang");
  });

  it.each([
    [
      "ar",
      "rtl",
      "التقط صورة شخصية",
      "التقط صورة شخصية واضحة",
      "المتابعة إلى الكاميرا",
    ],
    ["en", "ltr", "Take a selfie", "Take one clear selfie", "Continue to camera"],
  ] as const)(
    "renders localized instructions and start action in %s",
    async (locale, dir, title, instruction, startLabel) => {
      sessionStorage.setItem("locale", locale);
      const onStart = vi.fn();
      render(
        <LocaleProvider>
          <BiometricIntro
            instructions={["CAPTURE_ONE_CLEAR_FACE_SELFIE"]}
            onStart={onStart}
          />
        </LocaleProvider>,
      );

      expect(await screen.findByRole("heading", { name: title })).toBeInTheDocument();
      expect(screen.getByText(instruction)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: startLabel })).toBeInTheDocument();
      expect(document.documentElement.dir).toBe(dir);
      expect(document.documentElement.lang).toBe(locale);
      fireEvent.click(screen.getByRole("button", { name: startLabel }));
      expect(onStart).toHaveBeenCalledTimes(1);
    },
  );
});
