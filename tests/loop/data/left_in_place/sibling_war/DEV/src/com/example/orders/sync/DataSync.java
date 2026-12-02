package com.example.orders.sync;

import javax.annotation.PostConstruct;

import org.springframework.stereotype.Component;

import com.example.orders.common.CodeUtil;

@Component
public class DataSync {
    @PostConstruct
    public void start() {
        System.out.println("sync sync " + CodeUtil.encode("start"));
    }
}
