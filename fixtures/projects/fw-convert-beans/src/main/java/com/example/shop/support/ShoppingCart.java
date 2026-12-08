package com.example.shop.support;

import java.util.ArrayList;
import java.util.List;

/** B-prototype: scope="prototype". */
public class ShoppingCart {
    private final List<String> items = new ArrayList<>();

    public void add(String code) { items.add(code); }
    public List<String> getItems() { return items; }
}
