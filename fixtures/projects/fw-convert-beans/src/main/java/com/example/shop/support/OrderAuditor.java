package com.example.shop.support;

/** B-byName: default-autowire="byName" of context-shop.xml fills taxPolicy and greetingService by name. */
public class OrderAuditor {
    private TaxPolicy taxPolicy;
    private com.example.shop.service.GreetingService greetingService;

    public void setTaxPolicy(TaxPolicy taxPolicy) { this.taxPolicy = taxPolicy; }
    public TaxPolicy getTaxPolicy() { return taxPolicy; }
    public void setGreetingService(com.example.shop.service.GreetingService g) { this.greetingService = g; }
    public com.example.shop.service.GreetingService getGreetingService() { return greetingService; }
}
