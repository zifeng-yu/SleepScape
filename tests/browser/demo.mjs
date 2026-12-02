import { expect } from "@playwright/test";

// All dashboard tests verify the synthetic backend before opening a page.
export async function checkDemo({ request, page }) {
    const response = await request.get("/api/v1/status");
    expect(response.ok()).toBe(true);
    expect((await response.json()).demo).toBe(true);
    page.on("pageerror", (error) => { throw error; });
}
