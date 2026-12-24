package com.example.museum.support;

import org.aspectj.lang.ProceedingJoinPoint;
import org.aspectj.lang.annotation.Around;
import org.aspectj.lang.annotation.Aspect;
import org.springframework.stereotype.Component;

/** Runs only while aop:aspectj-autoproxy (or what replaced it) is on: the label gets its suffix here. */
@Aspect
@Component
public class LabelAspect {

    @Around("execution(String com.example.museum.exhibit.ExhibitService.label(..))")
    public Object mark(ProceedingJoinPoint call) throws Throwable {
        return call.proceed() + " (checked)";
    }
}
