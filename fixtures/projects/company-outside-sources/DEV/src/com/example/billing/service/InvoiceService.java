package com.example.billing.service;

import javax.annotation.Resource;

import org.springframework.stereotype.Service;

@Service
public class InvoiceService {
    @Resource(name = "billingProperties")
    private java.util.Properties properties;

    public String title() {
        return properties.getProperty("billing.title");
    }
}
