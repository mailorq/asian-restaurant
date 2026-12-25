export type Category = "dish" | "drink" | "dessert";

export interface Product {
  id: number;
  code: string;
  category: Category;
  name: string;
  description: string;
  price: number;
  image: string | null;
  ingredients: string[];
  allergens: string[];
  // without it an empty list says nothing: nobody has checked the dish
  allergens_declared: boolean;
  is_featured: boolean;
  available: boolean;
  stock: number;
}

export const CATEGORY_LABELS: Record<Category, string> = {
  dish: "Блюда",
  drink: "Напитки",
  dessert: "Десерты",
};

export const CATEGORY_LABEL_ONE: Record<Category, string> = {
  dish: "Блюдо",
  drink: "Напиток",
  dessert: "Десерт",
};

export function allergensText(product: { allergens: string[]; allergens_declared: boolean }): string {
  if (product.allergens.length) return `Аллергены: ${product.allergens.join(", ")}`;
  return product.allergens_declared ? "Аллергены не заявлены" : "Аллергены не указаны, уточните в ресторане";
}

export const formatPrice = (value: number): string => `${value} ₴`;
