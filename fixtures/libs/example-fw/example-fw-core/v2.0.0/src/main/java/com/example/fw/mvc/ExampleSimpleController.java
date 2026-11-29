package com.example.fw.mvc;

import com.example.fw.service.ExampleServiceManagerImpl;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.springframework.web.servlet.ModelAndView;
import org.springframework.web.servlet.mvc.Controller;

/** Answers {@code *.mvc} addresses with the JSP view named by the path ({@code /a/b.mvc} renders {@code a/b}). */
public class ExampleSimpleController implements Controller {

    private ExampleServiceManagerImpl serviceManager;

    @Override
    public ModelAndView handleRequest(HttpServletRequest request, HttpServletResponse response) {
        String path = request.getServletPath();
        if (path == null || path.isEmpty()) {
            path = request.getRequestURI().substring(request.getContextPath().length());
        }
        String view = path.startsWith("/") ? path.substring(1) : path;
        int dot = view.lastIndexOf('.');
        if (dot > 0) {
            view = view.substring(0, dot);
        }
        return new ModelAndView(view);
    }

    public ExampleServiceManagerImpl getServiceManager() {
        return serviceManager;
    }

    public void setServiceManager(ExampleServiceManagerImpl serviceManager) {
        this.serviceManager = serviceManager;
    }
}
