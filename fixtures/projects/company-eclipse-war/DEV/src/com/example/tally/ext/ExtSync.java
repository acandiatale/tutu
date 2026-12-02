package com.example.tally.ext;

import javax.annotation.PostConstruct;

import org.springframework.stereotype.Component;

import com.example.tally.common.CodeUtil;

@Component
public class ExtSync {
    @PostConstruct
    public void start() {
        System.out.println("ext sync " + CodeUtil.encode("start"));
    }
}
