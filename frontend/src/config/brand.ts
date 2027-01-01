/**
 * Product name shown in the browser title, login page and navigation.
 * The final brand has not been chosen yet. To rename the product, set VITE_PRODUCT_NAME in
 * frontend/.env (for example VITE_PRODUCT_NAME=Your Product) and rebuild. No code change needed.
 */
const configured = (import.meta.env.VITE_PRODUCT_NAME as string | undefined)?.trim()
export const PRODUCT_NAME: string = configured || 'BillGuard AI'
