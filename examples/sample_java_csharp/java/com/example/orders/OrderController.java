package com.example.orders;

import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.client.RestTemplate;

@RestController
@RequestMapping("/api/orders")
public class OrderController {
    private final RestTemplate restTemplate = new RestTemplate();

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    @PreAuthorize("isAuthenticated()")
    public OrderResponse create(@Valid @RequestBody OrderRequest request) {
        if (request.quantity() <= 0) {
            throw new IllegalArgumentException("Quantidade inválida");
        }
        restTemplate.postForObject("https://billing.example.com/invoices", request, String.class);
        return new OrderResponse(1L, "created");
    }

    @GetMapping("/{id}")
    public OrderResponse find(@PathVariable Long id, @RequestParam(required = false) String expand) {
        return new OrderResponse(id, "created");
    }
}
