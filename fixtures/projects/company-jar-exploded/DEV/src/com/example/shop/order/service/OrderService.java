package com.example.shop.order.service;

import java.util.Arrays;
import java.util.List;

import org.springframework.stereotype.Service;

import com.example.stamp.Stamp;

@Service
public class OrderService {
    public List<String> recent() {
        return Arrays.asList(Stamp.seal("A-100"), Stamp.seal("A-101"));
    }
}
