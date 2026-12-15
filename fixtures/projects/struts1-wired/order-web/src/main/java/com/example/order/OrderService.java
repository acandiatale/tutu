package com.example.order;

import java.util.ArrayList;
import java.util.List;

public class OrderService {
    private final List<String> orders = new ArrayList<String>();

    public List<String> list() {
        return orders;
    }
}
