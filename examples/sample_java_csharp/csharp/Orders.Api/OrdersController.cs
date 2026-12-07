using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;

namespace Orders.Api;

[ApiController]
[Route("api/[controller]")]
public class OrdersController : ControllerBase
{
    private readonly HttpClient _httpClient = new();

    [HttpPost]
    [Authorize]
    [ProducesResponseType(typeof(OrderResponse), 201)]
    public async Task<ActionResult<OrderResponse>> Create([FromBody] OrderRequest request)
    {
        if (request.Quantity <= 0) throw new ArgumentException("Quantidade inválida");
        await _httpClient.PostAsync("https://billing.example.com/invoices", null);
        return CreatedAtAction(nameof(Find), new { id = 1 }, new OrderResponse(1, "created"));
    }

    [HttpGet("{id}")]
    public ActionResult<OrderResponse> Find([FromRoute] long id, [FromQuery] string? expand = null)
        => Ok(new OrderResponse(id, "created"));
}

public record OrderRequest(long CustomerId, string Item, int Quantity);
public record OrderResponse(long Id, string Status);

public class OrderEntity
{
    public long Id { get; set; }
    public long CustomerId { get; set; }
    public string Status { get; set; } = "";
}

public class OrdersDbContext : DbContext
{
    public DbSet<OrderEntity> Orders { get; set; }
}
