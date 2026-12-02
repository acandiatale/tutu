package com.example.ledger.ext;

import javax.annotation.PostConstruct;

import org.springframework.stereotype.Component;

import com.example.ledger.common.CodeUtil;

@Component
public class ExtSync {
    @PostConstruct
    public void start() {
        System.out.println("ext sync " + CodeUtil.encode("start"));
    }
}
