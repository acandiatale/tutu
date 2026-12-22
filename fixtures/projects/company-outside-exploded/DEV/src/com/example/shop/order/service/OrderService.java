package com.example.shop.order.service;

import java.util.Arrays;
import java.util.List;

import org.springframework.stereotype.Service;

@Service
public class OrderService {
    public List<String> recent() {
        return Arrays.asList("A-100", "A-101");
    }
}
