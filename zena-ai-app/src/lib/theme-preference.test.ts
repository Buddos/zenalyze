import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  initializeZenaTheme,
  readSharedThemePreference,
  saveSharedThemePreference,
} from "@/lib/theme-preference";

const storage = new Map<string, string>();

describe("Zena theme preference", () => {
  beforeEach(() => {
    storage.clear();
    vi.stubGlobal("localStorage", {
      clear: () => storage.clear(),
      getItem: (key: string) => storage.get(key) ?? null,
      key: (index: number) => Array.from(storage.keys())[index] ?? null,
      removeItem: (key: string) => storage.delete(key),
      setItem: (key: string, value: string) => storage.set(key, String(value)),
      get length() {
        return storage.size;
      },
    });
    document.documentElement.className = "";
    document.documentElement.style.colorScheme = "";
    document.cookie = "user_theme=; path=/; max-age=0";
    document.cookie = "theme=; path=/; max-age=0";
  });

  afterEach(() => vi.unstubAllGlobals());

  it("uses the shared dashboard preference and falls back to its cookie", () => {
    localStorage.setItem("user_theme", "auto");
    expect(readSharedThemePreference()).toBe("auto");

    localStorage.removeItem("user_theme");
    document.cookie = "theme=dark; path=/";
    expect(readSharedThemePreference()).toBe("dark");
  });

  it("initializes Zena's theme from the shared preference", () => {
    localStorage.setItem("user_theme", "dark");

    initializeZenaTheme();

    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.style.colorScheme).toBe("dark");
    expect(localStorage.getItem("zena-theme")).toBe("dark");
  });

  it("persists a theme toggle for the dashboard and other same-origin pages", () => {
    saveSharedThemePreference("dark");

    expect(localStorage.getItem("user_theme")).toBe("dark");
    expect(document.cookie).toContain("user_theme=dark");
    expect(document.cookie).toContain("theme=dark");
  });
});
