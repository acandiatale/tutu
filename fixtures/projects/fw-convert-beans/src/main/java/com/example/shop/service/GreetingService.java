package com.example.shop.service;

import org.springframework.stereotype.Service;

/** C6: annotated with @Service, found by context:component-scan over com.example.shop.service. */
@Service("greetingService")
public class GreetingService {
    public String greet(String who) {
        return "Hello, " + who;
    }
}
